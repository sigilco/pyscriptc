"""Compile a directory as one module and resolve relative imports.

Each ``.py`` file becomes a dotted module under the directory name.
``from .util import add`` and ``from . import VERSION`` bind a function, a
module-level constant, or a class from another file in that tree. A class
export is the class the defining module already emits, including a subclass
of a class exported by another module in the tree.

Two directory shapes exist:

* A **package** directory: the tree is a library. ``__main__.py`` is the
  ``python -m`` script. Outside the whole-program island it is skipped and
  the compile says so; the island carries it as the importable
  ``<pkg>.__main__`` module.
* A **program** directory: the tree has a ``__main__.py`` at its root. That
  file is the entry point, the sibling modules are imported by their plain
  names (``import util``, ``from pkg import x``) exactly as ``sys.path[0]``
  would resolve them, and the whole tree compiles into one native binary.

A single file still refuses a relative import.

The merge reads each unit through the emit ``_ir`` accessors; the returned
module keeps the dict-IR on-disk shape.
"""

from __future__ import annotations

import ast
import copy
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyscriptc import boxed as _boxed
from pyscriptc import depircache as _depir
from pyscriptc.builtins import USER_EXC_BASE
from pyscriptc.emit._ir import (
    _has,
    _items,
    _kind,
    _node_name,
    _opt_int,
    _opt_record,
    _opt_span,
    _opt_str,
    _opt_str_or_none,
    _span_of,
)
from pyscriptc.errors import IRError
from pyscriptc.ir import IR_VERSION, SUBSET, cpython_version
from pyscriptc.log import emit_event
from pyscriptc.lower import Lowerer
from pyscriptc.lower._core import _negated_type_checking_guard, _type_checking_guard
from pyscriptc.lower._entry import _absolute_import_modules, _is_import_error_handler, _is_probe_guard_stmt
from pyscriptc.lower._stdlib_shared import _ERASED_MODULES
from pyscriptc.roots import RootSet, roots_for_directory
from pyscriptc.stdlib_queue import (
    PACK_MODULES,
    canonical_module,
    dependency_lanes,
    ffi_modules,
    module_status,
    staged_resources,
)
from pyscriptc.stdmore import PTR_CLASSES
from pyscriptc.tacc import tacc, tget, thas, tset

# Issue #665: the staged data root of the running program-island compile.
# `_program_island` writes the program directory's files here
# (relative to the compile-time directory) and the bootstrap rebases every
# module origin onto it, so `Path(__file__).parent` data lookups survive a
# relocation. Set by `stage_program_data_target`, cleared after the compile.
_STAGED_DATA_TARGET: Path | None = None


def _norm_rows(rows: list) -> list:
    from pyscriptc.tirserde import node_to_dict

    return [node_to_dict(row) for row in rows]


def stage_program_data_target() -> Path | None:
    """The staged data root of the running compile, None when none."""

    return _STAGED_DATA_TARGET


def lower_directory(
    root: Path,
    program_mode: bool = False,
    bridge: Any = None,
    entry: str | None = None,
    prefix: str = "",
    ffi: list[Any] | None = None,
    target: str | None = None,
    dep_roots: list[Path] | None = None,
    dep_lane_report: dict[str, dict[str, str]] | None = None,
    resource_root: str = "",
    config: Any = None,
    staged_data: list[tuple[Path, bytes]] | None = None,
    exclude: frozenset[Path] | None = None,
    unit_failures: list[dict[str, Any]] | None = None,
    bridged: bool = False,
    entry_attr: str | None = None,
) -> tuple[dict[str, Any], str]:
    """Lower a directory tree into one IR module.

    With ``entry`` the caller names the entry module (project mode): the
    module keeps its dotted name and its body becomes the program's entry
    function, exactly as ``__main__.py`` does in a program directory.
    ``prefix`` names the package the tree sits in (project mode's module
    root), so ``src/mylib`` lowers as ``mylib.*`` and not ``src.mylib.*``.

    ``dep_roots`` are extra module roots (one per unpacked pure-Python
    dependency wheel, issue #398): each lowers into the same merged IR with
    its plain import name, exactly the way a program's sibling modules
    merge. ``dep_lane_report`` names the locked dependencies by import
    name, so a dependency on a lane the compiler cannot take is refused
    with the distribution and the lane hint.

    Fences follow the reach rule (issue #424): the program's own units are
    all-or-nothing, and a dependency unit that the program's import graph
    reaches refuses the compile with its fence, its code and the
    distribution that ships it. A dependency unit the program never
    reaches is pruned: CPython runs a module body only at the import that
    reaches it, so a body the program never triggers cannot affect the
    output, and the fences inside the pruned unit are reported in the
    ``_notes`` list instead of blocking the compile.
    """

    if config is None:
        try:
            from pyscriptc.config import load_config

            config = load_config(root)
        except Exception:
            config = None

    units, skipped = _discover(root, program_mode, entry=entry, prefix=prefix, exclude=exclude)
    _discover_event(root, units, skipped)
    program = program_mode or _is_program_dir(root)
    dep_units, dep_fences = _discover_dep_roots(dep_roots or [])
    if dep_fences:
        return _fenced_module(root, dep_fences), ""
    kept, catalogued, pruned = _prune_unreached(units, dep_units, program=program, entry=entry)
    units, program_catalogued = _catalog_dead_branch_units(units, dep_units, program=program, entry=entry)
    catalogued = [*catalogued, *program_catalogued]
    root_set = roots_for_directory(root)
    merged, notes = _lower_units(
        [*units, *kept],
        root,
        program=program,
        entry=entry,
        package_mode=program_mode and entry is None,
        bridge=bridge,
        ffi=ffi,
        target=target,
        dep_names={name for name, _path, _is_package in kept},
        dep_lane_report=dep_lane_report,
        catalog_units=catalogued,
        resource_root=resource_root,
        config=config,
        main_package=(prefix or root.name) if entry is None and program_mode and not _is_program_dir(root) else "",
        path0=root.resolve().parent
        if (program_mode or entry is not None) and not _is_program_dir(root)
        else root.resolve(),
        staged_data=staged_data or [],
        unit_failures=unit_failures,
        roots=root_set,
        bridged=bridged,
        entry_attr=entry_attr,
    )
    if skipped:
        notes = [*notes, *[_skip_note(root, rel) for rel in skipped]]
    notes = [*notes, *[_pruned_note(name, path) for name, path, _is_package in pruned]]
    notes = [*notes, *[_catalogued_note(name, path) for name, path, _is_package in catalogued]]
    if notes:
        tset(merged, "_notes", notes)
    return merged, ""


def _catalog_dead_branch_units(
    units: list[tuple[str, Path, bool]],
    dep_units: list[tuple[str, Path, bool]],
    *,
    program: bool,
    entry: str | None,
) -> tuple[list[tuple[str, Path, bool]], list[tuple[str, Path, bool]]]:
    """Move program units reachable only through statically dead guard branches to the catalogue.

    The whole-tree rule of issue #424 stays for code the user wrote: a
    program unit the naive import scan cannot reach still lowers and still
    fences. The one exception is exact, not heuristic: when every import
    that reaches a unit sits inside the statically dead branch of a
    compile-time-foldable optional-import guard (issue #1337), the unit is
    provably never imported — the dead branch does not exist in the compiled
    binary — so it takes the catalogue treatment a dependency unit would:
    it stays in the export table, does not lower, and its fences do not
    refuse. This is what lets a both-worlds package ship a pure-python
    fallback module inside its own tree: the compiled world binds the
    intrinsic branch and the fallback file is inert cargo, while the
    interpreted world imports it for real.
    """

    if not units:
        return units, []
    combined: list[tuple[str, Path, bool]] = [*units, *dep_units]
    seeds = _program_seeds(units, program=program, entry=entry)
    naive = _reachable_modules(combined, seeds)
    live = _reachable_modules(combined, seeds, dead_aware=True)
    kept: list[tuple[str, Path, bool]] = []
    catalogued: list[tuple[str, Path, bool]] = []
    for unit in units:
        name = unit[0]
        if name in naive and name not in live:
            catalogued.append(unit)
        else:
            kept.append(unit)
    return kept, catalogued


def _prune_unreached(
    units: list[tuple[str, Path, bool]],
    dep_units: list[tuple[str, Path, bool]],
    *,
    program: bool,
    entry: str | None,
) -> tuple[list[tuple[str, Path, bool]], list[tuple[str, Path, bool]], list[tuple[str, Path, bool]]]:
    """Split the dependency units by how the program's import graph reaches them.

    Three buckets come out:

    * **kept** - the dependency units the entry's import graph reaches.
      They lower into the program and their fences refuse the compile.
    * **catalogued** - the dependency units the program's tree references
      but the entry does not reach. They stay in the export table (the
      import of an unreached program module binds the way CPython's
      would), but they do not lower and their fences do not refuse.
    * **pruned** - the dependency units nothing in the program imports.
      They are dropped entirely and their fences stop being root fences
      (issue #424).

    The program's own units are always kept: the whole-tree rule stays for
    code the user wrote.

    The pruning is sound because of CPython's import-time side effect
    rule: a module body runs once, at the import that reaches it, and
    never otherwise. A dependency module the entry never reaches never
    runs, so its body cannot affect the program's output and a fence
    inside it cannot change what the compiled program does.

    The reach walk is static and name-based: it follows the same import
    statements the program plan does, and a dynamic import
    (`importlib.import_module`, `__import__`) does not lower, so no
    lowered program can reach past it.
    """

    if not dep_units:
        empty_kept: list[tuple[str, Path, bool]] = []
        empty_catalogued: list[tuple[str, Path, bool]] = []
        empty_pruned: list[tuple[str, Path, bool]] = []
        return empty_kept, empty_catalogued, empty_pruned
    combined: list[tuple[str, Path, bool]] = []
    for unit in units:
        combined.append(unit)
    for unit in dep_units:
        combined.append(unit)
    seed_names: list[str] = []
    for name, _path, _is_package in units:
        seed_names.append(name)
    reached = _reachable_modules(combined, _program_seeds(units, program=program, entry=entry), dead_aware=True)
    referenced = _reachable_modules(combined, seed_names, dead_aware=True)
    kept: list[tuple[str, Path, bool]] = []
    catalogued: list[tuple[str, Path, bool]] = []
    pruned: list[tuple[str, Path, bool]] = []
    for unit in dep_units:
        name = unit[0]
        if name in reached:
            kept.append(unit)
        elif name in referenced:
            catalogued.append(unit)
        else:
            pruned.append(unit)
    return kept, catalogued, pruned


def _lower_units(
    units: list[tuple[str, Path, bool]],
    root: Path,
    *,
    program: bool,
    entry: str | None,
    bridge: Any,
    ffi: list[Any] | None,
    target: str | None,
    dep_names: set[str],
    dep_lane_report: dict[str, dict[str, str]] | None = None,
    catalog_units: list[tuple[str, Path, bool]] | None = None,
    resource_root: str = "",
    config: Any = None,
    main_package: str = "",
    path0: Path | None = None,
    staged_data: list[tuple[Path, bytes]] | None = None,
    payload_root: Path | None = None,
    package_mode: bool = False,
    unit_failures: list[dict[str, Any]] | None = None,
    roots: RootSet | None = None,
    bridged: bool = False,
    entry_attr: str | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Lower a set of module units into one IR module.

    The units are the program's own modules plus the dependency roots'
    (issue #398), and they share one export table, so a dependency module
    imports by its plain name exactly like a sibling. Any fence in any
    unit that is still here refuses the whole compile: the pruning in
    ``lower_directory`` has already dropped the unreached dependency
    units, so a fence that survives the split is a reached one. A fence
    inside a reached dependency names the distribution that ships it, so
    the user knows which dependency to fix.

    ``catalog_units`` are the dependency units the program references but
    the entry does not reach (issue #424). They contribute their exports
    to the table, so an import in an unreached program module still
    binds, but they lower no code and their fences do not refuse: the
    entry never imports them, so CPython never runs their bodies.
    """

    root_set = roots if roots is not None else RootSet()
    # The native-plane data rebase (issue #1635): a program compile with
    # sibling data files threads the compile-time root and the program name
    # into every unit, so `__file__` and the constants folded from it emit
    # the relocation rebase instead of the bare frozen path.
    data_base = payload_root if payload_root is not None else root
    data_rebase_root = os.path.abspath(str(data_base)) if staged_data else ""
    data_rebase_name = data_base.name if staged_data else ""

    # A bridge is built per file: mypy's TypeMap covers one module, so a
    # package tree runs the checker once per unit and lowering consults the
    # map of the file it is in (issue #258). A plain `CheckerBridge` is a
    # single-file map and stays the one-bridge-per-compile shape.
    per_file = getattr(bridge, "for_file", None)
    file_bridges: dict[str, Any] = {}

    def bridge_for(path: Path) -> Any:
        if per_file is None:
            return bridge
        found = file_bridges.get(str(path))
        if found is None:
            found = per_file(path)
            file_bridges[str(path)] = found
        return found

    # The island group (the plane split's cycle rule): the modules on a
    # module-level import cycle, closed under their imports. The group is
    # computed on the source import graph, before the catalog pass, so the
    # export table the units read already says which definitions the group
    # keeps.
    island_group: set[str] = set()
    if program and _boxed.definitions_tier():
        island_group = _program_island_group(units, _program_cycle_members(units))

    # The catalog pass runs the same lowering over each unit to learn the
    # exports, so it needs the same bridges and the same pin map: a def
    # the checker proved keeps its export instead of being reported as
    # unexported.
    dep_cache = _open_dep_cache(
        [u for u in units if u[0] in dep_names],
        catalog_units or [],
        target=target,
        config=config,
        lanes=dep_lane_report,
        resource_root=resource_root,
        ffi=ffi,
        bridged=bridged,
    )
    # The `--ffi` manifests bind every unit of the tree (issue #1453), and
    # the catalog pass is a lowering pass too: without the table here a
    # sibling's handle annotation fenced, its definition left the export
    # table and the caller's import fenced after it.
    # The whole-program island force (#2536): a vendored closure the user
    # does not control splits across the planes statistically, and the seam
    # then refuses the compile no matter how small the application is. The
    # force skips the analysis pipeline entirely - the catalog included,
    # since nothing the island carries reads the export table - and every
    # unit rides the island floor, which carries the same semantics, at the
    # cost of the closure's native speedups.
    if program and _boxed.force_island():
        forced = _program_island(
            units,
            data_base,
            entry,
            main_package,
            path0,
            staged_data=staged_data or [],
            package_mode=package_mode,
            entry_attr=entry_attr,
        )
        if forced is not None:
            _finish_dep_cache(dep_cache)
            return forced, []
    with ffi_modules(ffi or []):
        exports, failed = _catalog(
            [*units, *(catalog_units or [])],
            program,
            entry=entry,
            target=target,
            config=config,
            bridge=bridge_for,
            island_group=island_group,
            unit_failures=unit_failures,
            roots=root_set,
            dep_cache=dep_cache,
        )
    _catalog_event(root, units, catalog_units or [], exports, failed)
    if dep_cache is not None:
        for name, _path, _is_package in catalog_units or []:
            if name in dep_cache.cat_hits:
                dep_cache.hit(name)
            else:
                dep_cache.miss(name)

    if program:
        fences, owners, _cycles = _program_plan(units, exports, entry=entry, island_group=island_group, root=root)
        if fences:
            # boxed:begin
            island = _program_island(
                units,
                data_base,
                entry,
                main_package,
                path0,
                staged_data=staged_data or [],
                package_mode=package_mode,
                entry_attr=entry_attr,
            )
            if island is not None:
                _finish_dep_cache(dep_cache)
                return island, []
            # boxed:end
            _finish_dep_cache(dep_cache)
            return _fenced_module(root, fences), []
    else:
        owners = {}
    program_class_exports: dict[str, dict[str, Any]] = {}
    for unit_name, _unit_path, _unit_pkg in units:
        for _export_name, row in (exports.get(unit_name) or {}).items():
            if not isinstance(row, dict) or tget(row, "kind") != "class" or not thas(row, "info"):
                continue
            class_name = tget(row, "name")
            if isinstance(class_name, str) and class_name and class_name not in program_class_exports:
                program_class_exports[class_name] = copy.deepcopy(tacc(row, "info"))
    ir_common = _dep_ir_common(dep_cache, program, entry, dep_names, island_group, root_set, exports)
    if ir_common is not None:
        # Closed-world dispatch reads the whole active class table, not only
        # the import rows one unit names. A sibling subclass is therefore
        # cache-relevant even when the unit never imports it directly.
        tset(ir_common, "classes", _depir.digest_of(program_class_exports))

    functions: list[dict[str, Any]] = []
    classes: list[dict[str, Any]] = []
    fences: list[dict[str, Any]] = []
    unit_globals: list[dict[str, Any]] = []
    notes: list[str] = []  # boxed:begin N2: the advisory notes of every unit.
    # Issue #1309: the specialization rows of every unit, in unit order.
    specializations: list[dict[str, Any]] = []
    class_names: dict[str, dict[str, Any]] = {}
    exc_n = USER_EXC_BASE
    needs_island = False  # boxed
    island_modules: dict[str, str] = {}  # boxed
    plane_functions: dict[str, str] = {}  # boxed
    plane_classes: dict[str, str] = {}  # boxed
    plane_demoted: dict[str, str] = {}  # boxed
    plane_top_island = False  # boxed
    with ffi_modules(ffi or []), dependency_lanes(dep_lane_report or {}), staged_resources(resource_root):
        for name, path, is_package in units:
            try:
                unit_exc = 0
                unit_fence_dicts: list[dict[str, Any]] = []
                module: dict[str, Any] | None = None
                ir_ctx: dict[str, Any] | None = None
                if dep_cache is not None and name in dep_names and dep_cache.cacheable(name):
                    ir_ctx = {
                        **ir_common,
                        "kind": "ir",
                        "pkg": is_package,
                        "owned": owners.get(name, []),
                        "exc_base": exc_n,
                        "island_unit": name in island_group,
                    }
                    payload = dep_cache.load("ir", name, ir_ctx)
                    if payload is not None and _reads_hold(_depir.decode_reads(tacc(payload, "reads")), exports):
                        module = tacc(payload, "module")
                        unit_exc = tacc(payload, "exc_used")
                        unit_fence_dicts = tacc(payload, "module_fences")
                        dep_cache.hit(name)
                if module is None:
                    module, unit_exc, unit_fence_dicts = _lower_one_unit(
                        name,
                        path,
                        is_package,
                        exports=exports,
                        owners=owners,
                        exc_n=exc_n,
                        program=program,
                        entry=entry,
                        dep_names=dep_names,
                        root_set=root_set,
                        island_group=island_group,
                        target=target,
                        config=config,
                        bridge_for=bridge_for,
                        dep_cache=dep_cache,
                        ir_ctx=ir_ctx,
                        data_rebase_root=data_rebase_root,
                        data_rebase_name=data_rebase_name,
                        program_classes=program_class_exports,
                    )
                # boxed:begin
                needs_island = needs_island or _boxed.unit_needs_island(module)
                # The per-module island seeds: one fenced unit keeps its own
                # seed, so the program does not run whole island-side. An island
                # group member does not: the group's bootstrap execs its body
                # (its imports need the finder), so a second seed would run it
                # twice.
                seed = _opt_str_or_none(module, "islandSource")
                if seed and name not in island_group:
                    tset(island_modules, name, seed)
                plan = _opt_record(module, "fallback") or {}
                for fn_name, plane in (_opt_record(plan, "functions") or {}).items():
                    plane_functions[_qualified_plane_name(name, fn_name)] = plane
                for cls_name, plane in (_opt_record(plan, "classes") or {}).items():
                    plane_classes[_qualified_plane_name(name, cls_name)] = plane
                for demoted, reason in (tget(plan, "demotedBy") or {}).items():
                    plane_demoted.setdefault(_qualified_plane_name(name, demoted), reason)
                if name == (entry or "__main__") and tget(plan, "moduleTopLevel") == _boxed.ISLAND:
                    plane_top_island = True
                # Refs #641: the module-level island refusals (a cross-package
                # import of a definition the other module planned for the island)
                # belong to no definition, so the unit's own island planning
                # drops them with the module-level fences. The merge keeps them.
                if unit_fence_dicts:
                    tset(module, "fences", [*_items(module, "fences"), *unit_fence_dicts])
                # boxed:end
                exc_n += unit_exc
                for fn in _items(module, "functions"):
                    functions.append(fn)
                # The entry module carries no `__init__` (its body IS the
                # program), so its global slot initializers ride the unit's
                # `globals` — carry them into the merge or the binary main
                # never emits them and the first slot read raises
                # `global is unset` (the annotated-list repro of #1892).
                # Non-entry modules hold none: theirs prepend to their own
                # `__init__` at lowering time.
                unit_globals.extend(_items(module, "globals"))
                for cls in _items(module, "classes"):
                    previous = class_names.get(_node_name(cls))
                    if previous is not None:
                        # The merge compares semantically: either side's field
                        # or method records may carry the typed representation
                        # or the legacy dict one depending on the lowering path
                        # that produced them, and a representation difference is
                        # not a class difference.
                        if _norm_rows(_items(previous, "fields")) == _norm_rows(_items(cls, "fields")):
                            if _norm_rows(_items(previous, "methods")) == _norm_rows(_items(cls, "methods")):
                                continue
                        fences.append(
                            {
                                "code": "PS2002",
                                "message": f"class {_node_name(cls)} is defined in more than one module",
                                "span": _span_of(cls),
                                "function": None,
                            }
                        )
                        continue
                    class_names[_node_name(cls)] = cls
                    classes.append(cls)
                fences.extend(_items(module, "fences"))
                # boxed:begin
                # The advisory notes the unit's lowering recorded (N2,
                # issue #1308): an import routed to the island is a note,
                # not a fence, and the note rides the merged module so the
                # CLI prints it.
                notes.extend(_items(module, "_notes"))
                # Issue #1309: the unit's specialization rows join the
                # merge, unit order, like the notes.
                specializations.extend(_items(module, "specializations"))
                # boxed:end
            except Exception as exc:
                if not _note_unit_failure(unit_failures, path, exc):
                    raise
    _finish_dep_cache(dep_cache)
    if program and (needs_island or fences):
        # The per-module plane split: the entry's own top level decides
        # whether the program can keep both lanes. An entry whose top level
        # runs island-side has no native entry to call, so the program runs
        # whole island-side as before.
        #
        # The split also needs the program's modules to be plain siblings:
        # a package-shaped program (`python -m pkg`) imports its modules
        # under the package name and resolves relative imports against the
        # package, which the per-module seed (one namespace per module, no
        # finder bootstrap) cannot reproduce: the experiment shows the
        # island seed re-executing the package `__init__` (its prints
        # double) and an island function reading `__file__` unresolved.
        # Such a program runs whole island-side, as before.
        split_ready = (
            not plane_top_island
            and (island_modules or island_group)
            # The entry itself rides the island group: the group's bootstrap
            # imports it under its real name, so its main guard stays closed
            # and the program would never start. The whole-program island
            # (its bootstrap runs the entry as `__main__`) takes it.
            and (entry or "__main__") not in island_group
            and (
                not any(is_package for _name, _path, is_package in units)
                # The island group's bootstrap (one exec under CPython, with
                # a finder over the group's sources) reproduces the package
                # semantics for the group's own modules: the relative
                # imports resolve against the real package names. A package
                # shape outside the group still refuses, as before.
                or bool(island_group)
            )
        )
        if not split_ready:
            island = _program_island(
                units,
                data_base,
                entry,
                main_package,
                path0,
                staged_data=staged_data or [],
                package_mode=package_mode,
                entry_attr=entry_attr,
            )
            if island is not None:
                return island, []
    # boxed:end
    fences = _promote_definition_fences(fences, failed)
    fences = _mark_dep_fences(fences, units, dep_names, dep_lane_report)
    merged = {
        "irVersion": IR_VERSION,
        "subset": SUBSET,
        "cpython": cpython_version(),
        "sourceFile": str(root),
        "entry": _program_entry(functions, entry) if program else (_node_name(functions[0]) if functions else None),
        "functions": functions,
        "classes": classes,
        "fences": fences,
    }
    if unit_globals:
        tset(merged, "globals", unit_globals)
    # Issue #1309: the units' specialization rows merged above ride the
    # merged module, so `compile DIR --specializations` reports the whole
    # tree the way the merged IR reports the whole program.
    if specializations:
        tset(merged, "specializations", specializations)
    # boxed:begin
    if island_modules or island_group:
        # The seeds run in the order CPython finishes the bodies: a seed
        # that imports a sibling finds that sibling's namespace in
        # `sys.modules` (the runtime registers each seeded module under
        # its real name), so the defining module must be seeded first.
        finish = _program_finish_order(units, exports, entry=entry)
        tset(merged, "islandModules", {name: island_modules[name] for name in finish if name in island_modules})
        # The module source paths ride beside the seeds: the per-module
        # seed execs the source directly (no import machinery), so the
        # runtime seeds `__file__` into the module namespace itself -
        # rebased onto the staged data tree when the program carries one,
        # exactly the native lane's answer.
        unit_paths = {name: os.path.abspath(str(path)) for name, path, _is_package in units}
        tset(
            merged,
            "islandModulePaths",
            {name: unit_paths[name] for name in finish if name in island_modules and name in unit_paths},
        )
        if data_rebase_root:
            tset(merged, "dataRebase", {"root": data_rebase_root, "prog": data_rebase_name})
        tset(
            merged,
            "fallback",
            {
                "moduleTopLevel": _boxed.ISLAND if plane_top_island else _boxed.NATIVE,
                "functions": plane_functions,
                "classes": plane_classes,
                "topLevelFences": 1 if plane_top_island else 0,
                "demotedBy": plane_demoted,
            },
        )
    if island_group:
        # The island group: one bootstrap execs the group's module bodies
        # under CPython, with a finder over the group's own sources, so the
        # cycle resolves the way CPython always resolves it. The group's
        # modules are not seeded individually (their imports need the
        # finder); the bootstrap registers each in `sys.modules` under its
        # real name, so the native lane reaches them through the boxed seam.
        group_sources = {
            name: path.read_text(encoding="utf-8") for name, path, _is_package in units if name in island_group
        }
        group_packages = {name: is_package for name, _path, is_package in units if name in island_group}
        tset(
            merged,
            "islandGroup",
            _boxed.island_group_bootstrap(
                group_sources,
                group_packages,
                {name: str(path) for name, path, _ in units if name in island_group},
                rebase=(data_rebase_root, "pyscriptc-data", data_rebase_name) if data_rebase_root else None,
            ),
        )
    # boxed:end
    if program:
        # The entry carries the injected init calls at its import sites, so
        # the list only matters for a `--call` entry: drop the entry
        # module's own init from the list.
        entry_mod = tacc(merged, "entry").rsplit(".", 1)[0] if tacc(merged, "entry") else ""
        inits = [name for name in _module_init_order(owners, exports, functions) if name != f"{entry_mod}.__init__"]
        if inits:
            tset(merged, "moduleInits", inits)
    return merged, notes


def _open_dep_cache(
    kept: list[tuple[str, Path, bool]],
    catalogued: list[tuple[str, Path, bool]],
    *,
    target: str | None,
    config: Any,
    lanes: dict[str, dict[str, str]] | None,
    resource_root: str,
    ffi: list[Any] | None,
    bridged: bool = False,
) -> _depir.DepIrCache | None:
    """The pure-dependency IR cache of this compile, None when it does not apply (issue #416).

    A unit is cacheable when it lives in an unpacked wheel of the deps cache
    (its sha256 is the key). The store sits beside that cache, so a compile
    against an overridden cache directory keeps its IR with its wheels. A
    compile with no wheel-backed unit, an `--ffi` manifest or
    `PYSC_NO_DEP_IR_CACHE=1` keeps the uncached path.

    `bridged` says whether this pass runs with the inference bridge wired.
    The bridge changes a unit's signatures (a definition the engine proved
    keeps its export), so the IR of a bridged pass and the IR of a plain
    one are different artifacts: the flag rides the cache key, and the two
    passes never read each other's entries.
    """

    if not _depir.enabled():
        return None
    policy = _depir.policy_digest(config, lanes, resource_root, ffi)
    if policy is None:
        return None
    shas: dict[str, str] = {}
    wheel_root: Path | None = None
    for name, path, _is_package in [*kept, *catalogued]:
        found = _depir.wheel_sha(path)
        if found is not None:
            tset(shas, name, found[0])
            wheel_root = found[1]
    if not shas or wheel_root is None:
        return None
    base = _depir.base_of(wheel_root)
    return _depir.DepIrCache(
        base,
        _depir.target_triple(target),
        shas,
        {"policy": policy, "bridged": "1" if bridged else "0"},
    )


def _dep_ir_common(
    dep_cache: _depir.DepIrCache | None,
    program: bool,
    entry: str | None,
    dep_names: set[str],
    island_group: set[str],
    root_set: RootSet,
    exports: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, Any]:
    """The compile-wide part of every real-pass entry's context."""

    if dep_cache is None:
        return {}
    return {
        "program": program,
        "entry": entry,
        "deps": _depir.digest_of(sorted(dep_names)),
        "group": _depir.digest_of(sorted(island_group)),
        "roots": _depir.roots_digest(root_set),
        "keys": _depir.digest_of(sorted(exports)),
    }


def _finish_dep_cache(dep_cache: _depir.DepIrCache | None) -> None:
    """Emit the cache's audit events for this compile (hit or miss per wheel)."""

    if dep_cache is not None:
        dep_cache.finish()


def _lower_one_unit(
    name: str,
    path: Path,
    is_package: bool,
    *,
    exports: dict[str, dict[str, dict[str, Any]]],
    owners: dict[str, list[str]],
    exc_n: int,
    program: bool,
    entry: str | None,
    dep_names: set[str],
    root_set: RootSet,
    island_group: set[str],
    target: str | None,
    config: Any,
    bridge_for: Callable[[Path], Any],
    dep_cache: _depir.DepIrCache | None,
    ir_ctx: dict[str, Any] | None,
    data_rebase_root: str = "",
    data_rebase_name: str = "",
    program_classes: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], int, list[dict[str, Any]]]:
    """Lower one unit of the real pass: its module, the exception codes it used, its module fences.

    With ``ir_ctx`` the result is stored in the dependency IR cache (issue
    #416) as a pre-merge snapshot, together with the export entries the unit
    read, so the next compile that sees the same context skips this call.
    """

    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text, filename=str(path))
    if program:
        tree = _inject_inits(tree, owners.get(name, []), exports, name, is_package)
    lowerer = Lowerer(str(path), text, target=target, config=config)
    lowerer.data_rebase_root = data_rebase_root
    lowerer.data_rebase_name = data_rebase_name
    lowerer.module_name = name
    lowerer.is_package = is_package
    lowerer.package = exports
    lowerer.exc_n = exc_n
    lowerer.program = program
    lowerer.program_roots = dep_names
    lowerer.roots = root_set
    lowerer.module_init = program and name != "__main__" and name != entry
    lowerer.entry_module = entry is not None and name == entry
    # The per-module plane split: a program compile keeps the native
    # lane and the island lane side by side, so a call into another
    # module's island floor crosses the boundary instead of refusing.
    lowerer._boxed_plane_split = program and _boxed.definitions_tier()
    # The island group: this unit rides the island floor whole, so
    # its seed is its own source and CPython resolves the cycle.
    lowerer._boxed_island_unit = name in island_group
    lowerer._boxed_island_group = island_group
    lowerer.program_class_exports = program_classes or {}
    per_file_bridge = bridge_for(path)
    lowerer.bridge = per_file_bridge
    # The package-wide pin map rides the per-file bridge: the
    # lowerer reads it through the same handle (`pyscriptc infer`).
    lowerer.call_site_facts = getattr(per_file_bridge, "call_site_facts", None)
    module = lowerer.module(tree)

    exc_used = lowerer.exc_n - exc_n
    fence_dicts = [f.as_dict() for f in lowerer._boxed_module_fences]
    if dep_cache is not None and ir_ctx is not None:
        dep_cache.miss(name)
        rows = _depir.encode_reads(_export_entries_read(lowerer, exports))
        if rows is not None and dep_cache.store(
            "ir",
            name,
            ir_ctx,
            {
                "reads": rows,
                "module": module,
                "exc_used": exc_used,
                "module_fences": fence_dicts,
            },
        ):
            dep_cache.stored(name)
    return module, exc_used, fence_dicts


def _qualified_plane_name(module: str, name: str) -> str:
    """The plane map's name for a definition of `module`.

    The per-unit plan names its own definitions bare (`add`, `broken`);
    the merged plan is program-wide, so the names carry their module
    (`clean.add`, `dirty.broken`). A name the unit already qualified
    (the merged IR's own function names) keeps its spelling.
    """

    if not module or thas(name, ".") and name.startswith(module + "."):
        return name
    return f"{module}.{name}"


def _module_init_order(
    owners: dict[str, list[str]],
    exports: dict[str, dict[str, dict[str, Any]]],
    functions: list[dict[str, Any]],
) -> list[str]:
    """The module init functions, in the order their bodies ran.

    A program's module body runs when the program imports it, so a module
    that binds global slots initializes them at that point. The order is the
    import order: a module comes after the modules it imports.
    """

    names: set[str] = {str(tacc(fn, "name")) for fn in functions}
    ordered: list[str] = []
    seen: set[str] = set()

    def visit(name: str, stack: set[str]) -> None:
        if name in seen or name in stack:
            return
        stack.add(name)
        for child in owners.get(name, []):
            visit(child, stack)
        stack.discard(name)
        seen.add(name)
        candidate = f"{name}.__init__"
        if candidate in names:
            ordered.append(candidate)

    for module in sorted(list(owners)):
        visit(module, set())
    return ordered


# boxed:begin
def _program_island(
    units: list[tuple[str, Path, bool]],
    root: Path,
    entry: str | None,
    main_package: str,
    path0: Path | None,
    staged_data: list[tuple[Path, bytes]] | None = None,
    package_mode: bool = False,
    entry_attr: str | None = None,
) -> dict[str, Any] | None:
    """The program-wide island module, or None when the tier is off.

    Under `--fallback=cpython` a multi-module program with any unit on the
    island runs whole island-side (Refs #641): the per-unit plans stop at
    the module boundary, so the coarse unit is the program.

    `staged_data` are the program directory's non-Python files (issue
    #665): they ride the output under the same relative paths, and the
    bootstrap rebases every module origin from the compile-time directory
    onto the staged root, so `Path(__file__).parent` data lookups survive
    a relocation. When nothing is staged the origins stay compile-time
    (divergence 46 pins the unstaged lookup paths).
    """

    if not _boxed.definitions_tier():
        return None
    main = entry if entry is not None else "__main__"
    # `any(name == main ...)` is a bool-fold the lowered subset refuses
    # (a generator over a bool list). The loop keeps the same answer.
    found: bool = False
    for name, _path, _is_package in units:
        if name == main:
            found = True
    if not found:
        return None
    main_package = ""
    if entry is not None:
        is_package = False
        for name, _path, pkg in units:
            if name == entry and pkg:
                is_package = True
        main_package = entry if is_package else entry.rpartition(".")[0]
    staged_input: list[tuple[Path, bytes]] = staged_data if staged_data is not None else []
    staged: tuple[str, str] | None = stage_program_data(root, staged_input)
    # The selfpack (issue #678 follow-up): a program compile of the pyscriptc
    # package itself embeds the package's data files (runtime C sources,
    # target.json, native_packages.json, the vendored typeshed) so the
    # emitted binary is self-contained. Any other program compiles without
    # one: the payload would be dead weight in the binary.
    selfpack_payload, selfpack_dir = "", ""
    if root.name == "pyscriptc" and (root / "target.json").is_file():
        from pyscriptc import selfpack as _selfpack

        encoded = _selfpack.build_payload(_selfpack.collect_package_data(root))
        selfpack_payload = encoded
        selfpack_dir = _selfpack.digest_of(encoded)
    source, seed, code_cache = _boxed.program_island_source(
        units,
        entry=main,
        main_package=main_package,
        root=root,
        path0=path0 or root,
        staged_data=staged,
        selfpack=selfpack_payload,
        selfpack_dir=selfpack_dir,
        package_mode=package_mode,
        entry_attr=entry_attr,
    )
    module: dict[str, Any] = _boxed.program_island_module(source, root, seed, code_cache)
    # The `python -m pkg` shape (issue #765): the bootstrap's `__file__` is
    # the entry file path, the value CPython records for `-m`, so the
    # runtime keeps the mirrored argv[0] (the emitted binary's path)
    # instead of overriding it with the source path. A program directory
    # (`python DIR`) has no package namespace, so its argv[0] is the
    # directory as CPython records it.
    if package_mode:
        tset(module, "islandProgram", True)
    return module


def stage_program_data(
    root: Path,
    staged_data: list[tuple[Path, bytes]],
) -> tuple[str, str] | None:
    """Stage the program directory's files; returns the staged names.

    Issue #665: under the program-wide island the binary carries the code,
    but a `Path(__file__).parent / "data.json"` lookup resolves against the
    compile-time directory, which is gone on another machine. The staged
    files keep their program-relative paths under
    `<binary dir>/pyscriptc-data/<program name>/`, and the bootstrap rebases
    every module origin onto that tree, so the lookups land on the copy.
    The tree is resolved at run time from the running image, so a relocated
    output directory keeps working. Python sources stage as data too
    (issue #2530): the finder serves the embedded text first, so they never
    execute from here, but enumeration protocols, `.py`-as-data template
    reads and `inspect.getsource` all need the real files. Empty input
    stages nothing, so a program with no sibling files keeps today's
    behavior exactly.
    """

    if not staged_data:
        return None
    root_dir = stage_program_data_target()
    if root_dir is None:
        return None
    # `sorted(staged_data)` fences (PS2003: sorted takes scalar elements),
    # so the same order comes out of an insertion sort on the path. Path
    # ordering is by parts tuple, so equal strings order the same way.
    ordered: list[tuple[Path, bytes]] = []
    for entry in staged_data:
        ordered.append(entry)
    n: int = len(ordered)
    i: int = 0
    while i < n - 1:
        j: int = i + 1
        while j < n:
            a: tuple[Path, bytes] = ordered[i]
            b: tuple[Path, bytes] = ordered[j]
            if b[0].parts < a[0].parts:
                tset(ordered, i, b)
                tset(ordered, j, a)
            j = j + 1
        i = i + 1
    for rel, body in ordered:
        target = root_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    # A program that is itself a compiler (pyscriptc compiled with
    # --program) resolves packaging/runtime.lock.toml relative to its
    # package at run time; the lock lives outside the program directory in
    # the repo, so stage it next to the package data tree explicitly.
    from pyscriptc import embed as _embed

    lock = _embed.lock_path()
    if lock.is_file():
        target = root_dir.parent / "packaging" / lock.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(lock.read_bytes())
    return (root_dir.parent.name, root_dir.name)


# boxed:end


def _program_entry(functions: list[dict[str, Any]], entry: str | None = None) -> str | None:
    """The program's entry: the entry module's entry function, or the first function.

    The entry module's synthesized entry (`__entry__`, or `main` when the
    module has no `main` of its own) is the program's script body; it wins
    over the module's own functions.
    """

    if entry is not None:
        for suffix in ("__entry__", "main"):
            candidate = f"{entry}.{suffix}"
            for fn in functions:
                name: str = _node_name(fn)
                if name == candidate:
                    return candidate
        for fn in functions:
            name = _node_name(fn)
            if name.startswith(entry + "."):
                return name
    # The synthesized script body wins over a user `main`: the module's
    # own `main` runs when the body calls it, not instead of the body
    # (the import inits and the module-level statements live in the body).
    for fn in functions:
        name = _node_name(fn)
        if name == "__main__.__entry__":
            return name
    for fn in functions:
        name = _node_name(fn)
        if name == "__main__.main":
            return name
    for fn in functions:
        name = _node_name(fn)
        if name.startswith("__main__."):
            return name
    if not functions:
        return None
    first: str = _node_name(functions[0])
    return first


def _fenced_module(root: Path, fences: list[dict[str, Any]]) -> dict[str, Any]:
    """A module that carries only fences: the compile stops before emission."""

    return {
        "irVersion": IR_VERSION,
        "subset": SUBSET,
        "cpython": cpython_version(),
        "sourceFile": str(root),
        "entry": None,
        "functions": list(),
        "classes": list(),
        "fences": fences,
    }


def _program_seeds(units: list[tuple[str, Path, bool]], *, program: bool, entry: str | None) -> list[str]:
    """The modules a reach walk starts from.

    A program starts at its entry module: that is the code CPython runs,
    and what it imports is what runs. A library package has no entry, so
    the whole tree is the seed: every module can be imported by the
    package's consumer.
    """

    names = [name for name, _path, _is_package in units]
    if entry is not None and entry in names:
        return [entry]
    if program:
        mains = [name for name in ("__main__", "main") if name in names]
        if mains:
            return mains
    return names


def _reachable_modules(
    units: list[tuple[str, Path, bool]],
    seeds: list[str],
    dead_aware: bool = False,
) -> set[str]:
    """The module names the import graph reaches from the seeds.

    The walk follows the same import statements the program plan does,
    plus the parent edge a submodule import implies (`import pkg.sub`
    imports `pkg` first: CPython runs its body before the submodule
    binds). Only names in the unit table count; every other import is
    stdlib, a pack or a refused name and never a unit.
    """

    trees: dict[str, Any] = {}
    unit_paths: dict[str, Path] = {}
    package_names: set[str] = set()
    for name, path, is_package in units:
        tset(unit_paths, name, path)
        if is_package:
            package_names.add(name)

    def tree_of(name: str) -> Any:
        """The parse of one unit, on demand.

        The walk parses only the modules it reaches: a sibling scan can
        enumerate hundreds of files the program never imports, and the
        interpreter never reads them either. A file that does not parse
        answers an empty tree here — when the program truly reaches it the
        lowering parses it again and the syntax error refuses the compile
        with its span, exactly where the diagnostic belongs.
        """

        tree = tget(trees, name)
        if tree is not None:
            return tree
        path = unit_paths[name]
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeDecodeError):
            tree = ast.parse("", filename=str(path))
        tset(trees, name, tree)
        return tree

    # The reach walk needs the module names, not their exports: an empty
    # bucket per module is enough for the import resolvers to resolve a
    # name against the unit table.
    exports: dict[str, dict[str, dict[str, Any]]] = {}
    for name in unit_paths:
        tset(exports, name, {})

    def parents_of(name: str) -> list[str]:
        """The package bodies an import of `name` runs first.

        `import pkg.sub` imports `pkg` before `pkg.sub`: CPython runs the
        package's body first, so a fence in `pkg/__init__.py` matters even
        when the program only names the submodule.
        """

        parts = name.split(".")
        found: list[str] = []
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if parent in exports and parent not in found:
                found.append(parent)
        return found

    def edges_of(name: str) -> list[str]:
        found: list[str] = _program_imports(tree_of(name), exports, name, name in package_names, dead_aware=dead_aware)
        edges: list[str] = []
        for target in found:
            if target not in exports:
                continue
            if target not in edges:
                edges.append(target)
            for parent in parents_of(target):
                if parent not in edges:
                    edges.append(parent)
        return edges

    reached: set[str] = set()
    stack: list[str] = []
    for seed in seeds:
        if seed in exports and seed not in stack:
            stack.append(seed)
        stack.extend(parents_of(seed))
    while stack:
        name = stack.pop()
        if name not in exports or name in reached:
            continue
        reached.add(name)
        stack.extend(edges_of(name))
    return reached


def _pruned_note(name: str, path: Path) -> str:
    return (
        f"note: pruned {name} ({path}): the program's import graph does not reach it, "
        "so its fences do not block the compile"
    )


def _catalogued_note(name: str, path: Path) -> str:
    return (
        f"note: unreached {name} ({path}): the program imports it but the entry never reaches it, "
        "so its fences do not block the compile"
    )


def _dep_distribution(module: str, dep_lane_report: dict[str, dict[str, str]] | None) -> str:
    """The distribution that ships a dependency module.

    The lane report is keyed by import name (issue #398), and a dependency
    module's top-level package is the import name the distribution ships
    under, so the head of the dotted name finds the distribution.
    """

    if not dep_lane_report:
        return ""
    entry = dep_lane_report.get(module.split(".", 1)[0])
    if entry is None:
        return ""
    return tget(entry, "distribution", "")


def _mark_dep_fences(
    fences: list[dict[str, Any]],
    units: list[tuple[str, Path, bool]],
    dep_names: set[str],
    dep_lane_report: dict[str, dict[str, str]] | None,
) -> list[dict[str, Any]]:
    """Name the distribution on a fence that comes from a dependency.

    A fence inside a reached dependency refuses the compile, so the user
    needs to know which dependency to fix: the fence keeps its own code
    and gains the distribution that ships the offending module.
    """

    if not dep_names or not dep_lane_report:
        return fences
    by_file: dict[str, str] = {}
    for name, path, _is_package in units:
        if name in dep_names:
            by_file[str(path)] = name
    if not by_file:
        return fences
    out: list[dict[str, Any]] = []
    for fence in fences:
        span: dict[str, Any] = {}
        span_opt = _opt_span(fence)
        if span_opt is not None:
            span = span_opt
        module: str | None = None
        if _has(span, "file"):
            module = by_file.get(_opt_str(span, "file"))
        if module is None:
            out.append(fence)
            continue
        distribution = _dep_distribution(module, dep_lane_report)
        message: str = _opt_str(fence, "message")
        if distribution and distribution not in message:
            copy: dict[str, Any] = {}
            for key in fence:
                item: dict[str, Any] = fence[key]
                tset(copy, key, item)
            tset(copy, "message", f"{message} ({distribution} ships {module})")
            out.append(copy)
            continue
        out.append(fence)
    return out


def _program_plan(
    units: list[tuple[str, Path, bool]],
    exports: dict[str, dict[str, dict[str, Any]]],
    entry: str | None = None,
    island_group: set[str] | None = None,
    root: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[str]], set[str]]:
    """The program's import graph: cycles found, init owners assigned.

    CPython runs a module body once, at the first import that reaches it.
    The owner map says which module triggers each body, so the init call
    lands in the module whose import statement performs it. Only import-time
    edges close a cycle: a function-local import runs at call time, after
    the importing module's body finished, so it never does.

    A cycle is not a refusal under the boxed tier (Refs #641, the plane
    split's cycle rule): the members ride the island floor, whose bootstrap
    runs under CPython, and CPython resolves a cycle the way it always has.
    Without the tier there is no island floor to carry the cycle, so the
    cycle stays the refusal it was. The third value is the set of cycle
    members.

    `island_group` is the set of modules the island group's bootstrap
    imports. Their bodies run there, not at a native import site, so the
    owner map leaves them alone: a native init call would reach an island
    namespace that has no `__init__` to call.
    """

    trees: dict[str, Any] = {}
    files: dict[str, Path] = {}
    package_names: set[str] = set()
    for name, path, is_package in units:
        tset(trees, name, ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        tset(files, name, path)
        if is_package:
            package_names.add(name)
    edges: dict[str, list[str]] = {}
    for name in trees:
        tset(edges, name, _program_imports(trees[name], exports, name, name in package_names))
    # The statement that imports a module, so a cycle fence points at it.
    sites: dict[tuple[str, str], Any] = {}
    for name, tree in trees.items():
        for stmt in tree.body:
            for module, _local in _statement_imports(stmt, exports):
                sites.setdefault((name, module), stmt)
            for module in _relative_statement_imports(stmt, exports, name, name in package_names):
                sites.setdefault((name, module), stmt)
    # Only a module with script statements has an `__init__` export: its body
    # runs at import. A definition-only module contributes nothing.
    inited: set[str] = set()
    for name in exports:
        bucket = exports[name]
        if thas(bucket, "__init__"):
            inited.add(name)
    # A definition-only module whose import-time edges reach an inited
    # module still runs a body at import: the injected init call of the
    # child it owns. Its own init is load-bearing transitively, so the
    # owner attribution must treat it as inited - otherwise no module
    # ever calls its init and the chain to the child's global
    # initializers never runs (issue #1890).
    changed = True
    while changed:
        changed = False
        for name in trees:
            if name in inited:
                continue
            if any(child in inited for child in edges.get(name, [])):
                inited.add(name)
                changed = True

    fences: list[dict[str, Any]] = []
    owners: dict[str, list[str]] = {name: [] for name in trees}
    cycles: set[str] = set()
    state: dict[str, int] = {}
    stack: list[str] = []

    island_group_set: set[str] = island_group if island_group is not None else set()

    def visit(name: str) -> None:
        tset(state, name, 1)
        stack.append(name)
        children: list[str] = []
        if name in edges:
            children = edges[name]
        for child in children:
            if child not in trees:
                continue
            if state.get(child) == 1:
                cycle = stack[stack.index(child) :] + [child]
                if _is_package_submodule_cycle(cycle, package_names):
                    continue
                # The plane split's cycle rule: the members ride the island
                # floor, so the cycle is reported for the routing decision,
                # not refused. Without the tier there is no island floor to
                # carry it, so the cycle keeps its refusal.
                if _boxed.definitions_tier():
                    for member_name in cycle:
                        cycles.add(member_name)
                    continue
                fences.append(
                    {
                        "code": "PS2002",
                        "message": f"circular import: {' -> '.join(cycle)}",
                        "span": _cycle_span(files[name], sites.get((name, child))),
                        "function": None,
                    }
                )
                continue
            if state.get(child) == 2:
                continue
            if child in inited and child not in island_group_set:
                bucket = owners[name]
                bucket.append(child)
            visit(child)
        stack.pop()
        tset(state, name, 2)

    for name in _program_roots(trees, entry):
        if state.get(name) is None:
            visit(name)
    if root is not None:
        _plan_event(root, len(state), owners)
    if fences:
        empty_owners: dict[str, list[str]] = {}
        return fences, empty_owners, cycles
    return fences, owners, cycles


def _program_cycle_members(units: list[tuple[str, Path, bool]]) -> set[str]:
    """The units on a real module-level import cycle, from the sources.

    The walk follows the same import statements `_program_imports` reads,
    with an empty export table (module-name resolution only): a cycle is a
    property of the import graph, not of the export table.
    """

    names = {name for name, _path, _is_package in units}
    trees: dict[str, Any] = {
        name: ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for name, path, _ in units
    }
    packages: dict[str, int] = {name: int(is_package) for name, _path, is_package in units}
    edges: dict[str, list[str]] = {
        name: _program_imports(trees[name], {n: {} for n in names}, name, packages[name]) for name in trees
    }
    members: set[str] = set()
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(name: str) -> None:
        tset(state, name, 1)
        stack.append(name)
        for child in edges.get(name, []):
            if child not in edges:
                continue
            if state.get(child) == 1:
                cycle = stack[stack.index(child) :] + [child]
                if _is_package_submodule_cycle(cycle, packages):
                    continue
                for member_name in cycle:
                    members.add(member_name)
                continue
            if state.get(child) is None:
                visit(child)
        stack.pop()
        tset(state, name, 2)

    for name in _program_roots(trees, None):
        if state.get(name) is None:
            visit(name)
    return members


def _program_island_group(
    units: list[tuple[str, Path, bool]],
    cycles: set[str],
) -> set[str]:
    """The units that ride the island floor for the import cycle, closed.

    The cycle members, everything they import (transitively), and every
    package unit on the way join the island floor, so a unit of the group
    never calls a native definition of another module: the island-to-compiled
    seam stays where it was. The packages join for the same reason the
    per-module seeds cannot serve them (the package-shaped-program rule):
    a seeded submodule's relative import resolves through its package's
    namespace, so the package body must run in the same CPython image the
    group bootstrap owns; a disk-resident `__init__` would re-enter a
    submodule the group is still executing. The closure is computed on the
    source import graph, before the catalog pass, so the export table the
    units read already agrees on the routing.
    """

    names = {name for name, _path, _is_package in units}
    trees: dict[str, Any] = {
        name: ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for name, path, _ in units
    }
    packages: dict[str, int] = {name: int(is_package) for name, _path, is_package in units}
    edges: dict[str, list[str]] = {
        name: _program_imports(trees[name], {n: {} for n in names}, name, packages[name]) for name in trees
    }

    def parents_of(name: str) -> list[str]:
        parts = name.split(".")
        found: list[str] = []
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if parent in names and parent not in found:
                found.append(parent)
        return found

    group: set[str] = set(cycles)
    # The package units: a group's module's relative imports resolve
    # through its package chain, so the chain runs under the group
    # bootstrap too. A package that is not in the group runs from disk
    # instead, and its body re-enters the seeded module that is still
    # half-initialized, so the import fails with "cannot import name".
    # The packages join only when the cycle put a group there: without a
    # group the package-shaped program runs whole island-side, as before.
    if group:
        for name, _path, is_package in units:
            if is_package:
                group.add(name)
    work = list(group)
    while work:
        name = work.pop()
        for child in edges.get(name, []):
            if child in names and child not in group:
                group.add(child)
                work.append(child)
        for parent in parents_of(name):
            if parent not in group:
                group.add(parent)
                work.append(parent)
    return group


# boxed:end


def _program_finish_order(
    units: list[tuple[str, Path, bool]],
    exports: dict[str, dict[str, dict[str, Any]]],
    entry: str | None = None,
) -> list[str]:
    """The units in the order CPython finishes their bodies.

    The per-module plane split: each fenced unit's island seed execs into
    its own namespace, and a seed that imports a sibling needs that
    sibling's namespace to exist first. The order is the import-time graph
    in reverse (a module's body finishes before its importer's), so the
    seeds land in the order the bodies ran. A cycle member has no such
    order, so its seed skips the walk: the island group's bootstrap (one
    exec under CPython) runs the cycle bodies itself.
    """
    trees: dict[str, Any] = {
        name: ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for name, path, _ in units
    }
    packages: dict[str, int] = {name: int(is_package) for name, _, is_package in units}
    edges: dict[str, list[str]] = {name: _program_imports(trees[name], exports, name, packages[name]) for name in trees}
    order: list[str] = []
    state: dict[str, int] = {}
    cycles: set[str] = _program_plan(units, exports, entry=entry)[2]

    def visit(name: str) -> None:
        if name in cycles:
            return
        tset(state, name, 1)
        for child in edges.get(name, []):
            if child in trees and state.get(child) is None:
                visit(child)
        tset(state, name, 2)
        order.append(name)

    for name in _program_roots(trees, entry):
        if state.get(name) is None:
            visit(name)
    return order


def _program_roots(trees: dict[str, Any], entry: str | None = None) -> list[str]:
    """The order the graph walk starts in.

    The program's entry comes first: CPython runs it, and it is what
    reaches the other modules. The rest follow in name order.
    """

    roots: list[str] = []
    if thas(trees, "__main__"):
        roots.append("__main__")
    if entry is not None and entry in trees:
        rest: list[str] = []
        for name in roots:
            if name != entry:
                rest.append(name)
        roots = [entry, *rest]
    for name in sorted(list(trees)):
        if name not in roots:
            roots.append(name)
    return roots


def _is_package_submodule_cycle(cycle: list[str], packages: set[str]) -> bool:
    """True when a package unit imports its own submodule.

    A package unit's `__init__.py` exposing its submodules (or a submodule
    importing symbols from its containing package) forms an apparent cycle
    in the file-level import graph, but CPython runs the package body first
    and the submodule body within it without a cycle error.
    """
    for node in cycle:
        if node in packages:
            if all(m == node or m.startswith(node + ".") for m in cycle):
                return True
    return False


def _cycle_span(path: Path, stmt: ast.stmt | None) -> dict[str, Any]:
    """The span of the import statement that closes a cycle."""

    line: int = getattr(stmt, "lineno", 1) or 1
    col: int = getattr(stmt, "col_offset", 0) or 0
    end_line: int = getattr(stmt, "end_lineno", line) or line
    end_col: int = getattr(stmt, "end_col_offset", col) or col
    return {
        "file": str(path),
        "line": line,
        "col": col + 1,
        "endLine": end_line,
        "endCol": end_col + 1,
    }


def _program_imports(
    tree: ast.Module,
    exports: dict[str, dict[str, dict[str, Any]]],
    module: str = "",
    is_package: bool = False,
    dead_aware: bool = False,
) -> list[str]:
    """The program's own modules that this module imports, in source order.

    Relative imports (project mode's package units) resolve against the
    importing module's package: ``from . import x`` in ``pkg.a`` reaches
    ``pkg.x`` and, through it, ``pkg``'s own body.

    Only the imports that run at import time count. A function-local import
    runs when the function is called, so it cannot close an import-time
    cycle: CPython has already finished the importing module's body by then.
    The reach graph therefore skips function and method bodies.
    """

    found: list[str] = []

    def note(target: str) -> None:
        if target in exports and target not in found:
            found.append(target)

    def resolve(relative: ast.ImportFrom) -> list[str]:
        base = _base_of(module, is_package, relative.level)
        if base is None:
            return []
        base_name = ".".join(base)
        targets: list[str] = []
        if relative.module:
            dotted = ".".join([*base, *relative.module.split(".")])
            targets.append(dotted)
            targets.extend(f"{dotted}.{alias.name}" for alias in relative.names)
        else:
            for alias in relative.names:
                submodule = f"{base_name}.{alias.name}"
                if submodule in exports:
                    targets.append(submodule)
                elif base_name != module:
                    targets.append(base_name)
        return targets

    for node in _import_time_nodes(tree, exports if dead_aware else None):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in exports:
                    note(alias.name)
                else:
                    head = alias.name.split(".", 1)[0]
                    if head in exports:
                        note(head)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                if node.module in exports:
                    note(node.module)
                for alias in node.names:
                    child = f"{node.module}.{alias.name}"
                    if child in exports:
                        note(child)
                    elif (
                        node.module in exports
                        and alias.name not in exports[node.module]
                        and alias.name in {e.split(".")[-1] for e in exports if e.startswith(node.module + ".")}
                    ):
                        # CPython's submodule fallback (`from pkg.sub import
                        # blob` imports `pkg.sub.blob`): the import runs that
                        # module's body, so the reach edge exists.
                        note(child)
            elif node.level and module:
                for target in resolve(node):
                    note(target)
    return found


def _scan_closed_module(name: str, exports: dict[str, Any]) -> bool:
    """The reach scan's closed-table answer for one imported module.

    A conservative mirror of the lowerer's `_closed_import_module`: ffi and
    bridged modules count as open here, so a guard the scan cannot prove
    folds the way it always did — both branches walk. Scan-closed is a
    subset of lowering-closed, so a branch the scan calls dead is dead in
    lowering too, and pruning on its answer is sound.
    """

    if name == "__future__" or name in _ERASED_MODULES:
        return True
    root = name.split(".", 1)[0]
    if root in _ERASED_MODULES:
        return True
    if name in exports or root in exports:
        return True
    return canonical_module(name) in PACK_MODULES or module_status(name) is not None


def _guard_live_statements(stmt: ast.Try, exports: dict[str, Any]) -> list[ast.stmt] | None:
    """The statements of a compile-time-foldable optional-import guard that run.

    None when the shape is not a foldable guard (issue #1337). Mirrors the
    lowerer's `_bind_optional_import_try`: the probe answer is compile-time
    fixed because the import table is closed. When one try import misses the
    table, the imports before it ran, the failing import raised, and the
    rest of the try body is dead — the handler runs instead.
    """

    if stmt.orelse or stmt.finalbody or len(stmt.handlers) != 1:
        return None
    handler = stmt.handlers[0]
    if not _is_import_error_handler(handler.type):
        return None
    if not stmt.body or not handler.body:
        return None
    if not all(_is_probe_guard_stmt(part) for part in stmt.body):
        return None
    if not all(_is_probe_guard_stmt(part) for part in handler.body):
        return None
    if _absolute_import_modules(stmt.body) is None:
        return None
    prefix: list[ast.stmt] = []
    missing = False
    for part in stmt.body:
        part_modules = _absolute_import_modules([part]) or []
        if any(not _scan_closed_module(name, exports) for name in part_modules):
            missing = True
            break
        prefix.append(part)
    if missing:
        return [*prefix, *handler.body]
    return list(stmt.body)


def _import_time_nodes(tree: ast.Module, exports: dict[str, Any] | None = None) -> list[ast.AST]:
    """The import statements that run when the module body runs.

    A module body runs its top-level statements in order, so an import
    nested in a top-level `if`, `try`, `with` or `match` runs at import
    time too. A function or method body does not: its imports run at call
    time, after the importing module's body has finished, so they cannot
    close an import-time cycle .

    With `exports` the scan is dead-guard aware: the statically dead branch
    of a compile-time-foldable optional-import guard (issue #1337) does not
    contribute edges, exactly as `TYPE_CHECKING` branches do not.
    """

    found: list[ast.AST] = []

    def walk(stmts: list[ast.stmt]) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.Import | ast.ImportFrom):
                found.append(stmt)
                continue
            if isinstance(stmt, ast.If):
                # `TYPE_CHECKING` is false at runtime. Its imports are type-
                # checker-only, so they cannot close an import-time cycle
                # (packaging 26.3 uses this shape between specifiers and ranges).
                if _type_checking_guard(stmt.test):
                    walk(stmt.orelse)
                    continue
                if _negated_type_checking_guard(stmt.test):
                    walk(stmt.body)
                    continue
                walk(stmt.body)
                walk(stmt.orelse)
                continue
            if isinstance(stmt, ast.Try):
                if exports is not None:
                    live = _guard_live_statements(stmt, exports)
                    if live is not None:
                        walk(live)
                        continue
                walk(stmt.body)
                walk(stmt.orelse)
                walk(stmt.finalbody)
                for handler in stmt.handlers:
                    walk(handler.body)
                continue
            if isinstance(stmt, ast.With | ast.AsyncWith):
                walk(stmt.body)
                continue
            if isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    walk(case.body)
                continue
            if isinstance(stmt, ast.ClassDef):
                # A class body runs at import time: its imports are
                # import-time edges.
                walk(stmt.body)
                continue

    walk(tree.body)
    return found


def _base_of(module: str, is_package: bool, level: int) -> list[str] | None:
    """The package path a relative import resolves against, or None.

    Same shape as the lowerer's `_package_base`: level 1 is the containing
    package (or the module itself when it is a package), each extra level
    climbs one parent.
    """

    if level < 1 or not module:
        return None
    bits = module.split(".")
    if not is_package:
        bits = bits[:-1]
    drop = level - 1
    if drop > len(bits):
        return None
    return bits[: len(bits) - drop]


def _relative_statement_imports(
    stmt: ast.stmt,
    exports: dict[str, dict[str, dict[str, Any]]],
    module: str,
    is_package: bool,
) -> list[str]:
    """The program modules one relative import statement reaches."""

    if not (isinstance(stmt, ast.ImportFrom) and stmt.level and module):
        return []
    return [
        target
        for target in _program_imports(ast.Module(body=[stmt], type_ignores=[]), exports, module, is_package)
        if target in exports
    ]


def _statement_imports(stmt: ast.stmt, exports: dict[str, dict[str, dict[str, Any]]]) -> list[tuple[str, str]]:
    """The program modules one import statement brings in.

    Each entry is the module and the local name the import binds for it, so
    the init call can be spelled the way the importing module sees it.
    """

    found: list[tuple[str, str]] = []

    def note(module: str, local: str) -> None:
        if module not in exports:
            return
        if any(item[0] == module for item in found):
            return
        found.append((module, local))

    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            if alias.asname:
                note(alias.name, alias.asname)
                continue
            if alias.name in exports:
                note(alias.name, alias.name.split(".")[0])
                continue
            head = alias.name.split(".", 1)[0]
            if head in exports:
                note(head, head)
        return found
    if isinstance(stmt, ast.ImportFrom) and stmt.level == 0 and stmt.module:
        # `from pkg.mod import x` binds `pkg` (the top package) and runs
        # `pkg.mod`'s body, so the init call spells the dotted module path.
        note(stmt.module, stmt.module)
        for alias in stmt.names:
            note(f"{stmt.module}.{alias.name}", alias.asname or alias.name)
    return found


def _inject_inits(
    tree: ast.Module,
    owned: list[str],
    exports: dict[str, dict[str, dict[str, Any]]],
    module: str = "",
    is_package: bool = False,
) -> ast.Module:
    """Call the init of every module this one first imports.

    CPython runs an imported module's body at the import statement, so the
    call goes right after the statement that triggers it. A module this one
    does not own (another module already imported it) is left alone: its
    body already ran. A relative import (project mode) spells the call with
    the resolved dotted module name.
    """

    if not owned:
        return tree
    body: list[ast.stmt] = []
    done: set[str] = set()

    def emit(target: str, local: str, stmt: ast.stmt) -> None:
        if target not in owned or target in done:
            return
        done.add(target)
        body.append(_init_call(local, stmt))

    for stmt in tree.body:
        body.append(stmt)
        for target, local in _statement_imports(stmt, exports):
            emit(target, local, stmt)
        for target in _relative_statement_imports(stmt, exports, module, is_package):
            emit(target, target.split(".")[-1], stmt)
    tree.body = body
    ast.fix_missing_locations(tree)
    return tree


def _init_call(local: str, anchor: ast.stmt) -> ast.stmt:
    """`local.__init__()` as a statement, placed at the anchor's position.

    The path may be dotted (`pkg.mod`): the call then reads the submodule
    through the package the import bound, the way CPython reaches the
    module whose body runs at the import.
    """

    parts = local.split(".")
    value: ast.expr = ast.Name(id=parts[0], ctx=ast.Load())
    for part in parts[1:]:
        value = ast.Attribute(value=value, attr=part, ctx=ast.Load())
    call = ast.Call(
        func=ast.Attribute(
            value=value,
            attr="__init__",
            ctx=ast.Load(),
        ),
        args=[],
        keywords=[],
    )
    ast.copy_location(call, anchor)
    expr = ast.Expr(value=call)
    ast.copy_location(expr, anchor)
    return expr


def _note_unit_failure(unit_failures: list[dict[str, Any]] | None, path: Path, exc: Exception) -> bool:
    """Record one unit that could not be analysed (issue #730); True when handled.

    Report mode collects the file and the reason instead of aborting the
    whole tree; the compile path passes no list and the exception
    propagates unchanged.
    """

    if unit_failures is None:
        return False
    text = str(path)
    if not any(tacc(item, "file") == text for item in unit_failures):
        unit_failures.append({"file": text, "reason": f"{type(exc).__name__}: {exc}"})
    return True


def _catalog(
    units: list[tuple[str, Path, bool]],
    program: bool = False,
    entry: str | None = None,
    target: str | None = None,
    config: Any = None,
    bridge: Any = None,
    island_group: set[str] | None = None,
    unit_failures: list[dict[str, Any]] | None = None,
    roots: RootSet | None = None,
    dep_cache: _depir.DepIrCache | None = None,
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, dict[str, dict[str, Any]]]]:
    """Repeat until a subclass can see a base exported by an earlier pass.

    A round re-lowers every unit, but a unit's result depends only on its
    source, its checker facts and the export-table entries it read. The
    lowerer records the entries it read (issue #424), so a unit whose
    entries did not change since the previous round keeps that round's
    result instead of lowering again. The fixpoint test still runs over
    the whole table, so the rounds stop exactly where they stopped
    before.

    ``dep_cache`` (issue #416) warm-starts the table with the cached
    catalog result of each dependency unit and stores the units this run
    lowered once the table stops changing. A cached unit is reused only
    when the entries it read still hold the values it saw, so the fixpoint
    test below still decides where the rounds stop.
    """

    exports: dict[str, dict[str, dict[str, Any]]] = {}
    failed: dict[str, dict[str, dict[str, Any]]] = {}
    # unit name -> (entries read, the values they held, the exports, the
    # failed definitions, the exception-code counter it consumed).
    memo: dict[str, _CatalogMemo] = {}
    seeded: dict[str, _CatalogMemo] = {}
    roots_key = _depir.roots_digest(roots if roots is not None else RootSet()) if dep_cache is not None else ""
    group = sorted(island_group or set())
    plane = program and _boxed.definitions_tier()

    def cat_ctx(name: str, is_package: bool) -> dict[str, Any]:
        return {
            "kind": "cat",
            "program": program,
            "entry": entry,
            "pkg": is_package,
            "plane": plane,
            "island_unit": name in group,
            "roots": roots_key,
        }

    if dep_cache is not None:
        for name, _path, is_package in units:
            payload = dep_cache.load("cat", name, cat_ctx(name, is_package))
            if payload is None:
                continue
            reads = _depir.decode_reads(tacc(payload, "reads"))
            tset(
                seeded,
                name,
                _CatalogMemo(
                    reads=reads,
                    exports=tacc(payload, "exports"),
                    failed=tacc(payload, "failed"),
                    exc_used=tacc(payload, "exc_used"),
                    exc_base=tacc(payload, "exc_base"),
                ),
            )
            tset(exports, name, tacc(payload, "exports"))
        memo = dict(seeded)
    for _ in range(len(units) + 1):
        nxt, nxt_failed, round_memo = _catalog_once(
            units,
            exports,
            program,
            entry=entry,
            target=target,
            config=config,
            bridge=bridge,
            memo=memo,
            island_group=island_group or set(),
            unit_failures=unit_failures,
            roots=roots if roots is not None else RootSet(),
        )
        if nxt == exports:
            if dep_cache is not None:
                _store_catalog(dep_cache, units, round_memo, seeded, cat_ctx)
            return nxt, nxt_failed
        exports, failed = nxt, nxt_failed
        memo = round_memo
    return exports, failed


def _store_catalog(
    dep_cache: _depir.DepIrCache,
    units: list[tuple[str, Path, bool]],
    round_memo: dict[str, _CatalogMemo],
    seeded: dict[str, _CatalogMemo],
    cat_ctx: Callable[[str, bool], dict[str, Any]],
) -> None:
    """Persist the dependency units the converged catalog lowered this run."""

    for name, _path, is_package in units:
        done = round_memo.get(name)
        if done is None or not dep_cache.cacheable(name):
            continue
        if seeded.get(name) is done:
            dep_cache.cat_hits.add(name)
            continue
        rows = _depir.encode_reads(done.reads)
        if rows is None:
            continue
        dep_cache.store(
            "cat",
            name,
            cat_ctx(name, is_package),
            {
                "reads": rows,
                "exports": done.exports,
                "failed": done.failed,
                "exc_used": done.exc_used,
                "exc_base": done.exc_base,
            },
        )


@dataclass
class _CatalogMemo:
    """One unit's catalog result and the export-table entries it read.

    The entries are the unit's dirty-tracking: the unit lowers to the
    same thing in the next round when every entry it read holds the same
    value. The counter is how many exception codes the unit consumed, so
    a reused unit keeps the codes of the units before it.
    """

    reads: dict[tuple[str, str | None], Any]
    exports: dict[str, dict[str, Any]]
    failed: dict[str, dict[str, Any]]
    exc_used: int
    exc_base: int


def _catalog_once(
    units: list[tuple[str, Path, bool]],
    exports: dict[str, dict[str, dict[str, Any]]],
    program: bool = False,
    entry: str | None = None,
    target: str | None = None,
    config: Any = None,
    bridge: Any = None,
    memo: dict[str, _CatalogMemo] | None = None,
    island_group: set[str] | None = None,
    unit_failures: list[dict[str, Any]] | None = None,
    roots: RootSet | None = None,
) -> tuple[
    dict[str, dict[str, dict[str, Any]]],
    dict[str, dict[str, dict[str, Any]]],
    dict[str, _CatalogMemo],
]:
    found: dict[str, dict[str, dict[str, Any]]] = {}
    failed: dict[str, dict[str, dict[str, Any]]] = {}
    round_memo: dict[str, _CatalogMemo] = {}
    exc_n = USER_EXC_BASE
    for name, path, is_package in units:
        cached = memo.get(name) if memo is not None else None
        if cached is not None and cached.exc_base == exc_n and _catalog_entries_unchanged(cached, exports):
            # The unit's imports resolved to the same exports, so its
            # lowering is the same: the previous round's result stands.
            tset(found, name, cached.exports)
            if cached.failed:
                tset(failed, name, cached.failed)
            exc_n += cached.exc_used
            tset(round_memo, name, cached)
            continue
        try:
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text, filename=str(path))
            lowerer = Lowerer(str(path), text, target=target, config=config)
            lowerer.module_name = name
            lowerer.is_package = is_package
            lowerer.cataloguing = True
            lowerer.package = exports
            lowerer.exc_n = exc_n
            lowerer.program = program
            lowerer.module_init = program and name != "__main__" and name != entry
            lowerer.entry_module = entry is not None and name == entry
            if roots is not None:
                lowerer.roots = roots
            # The per-module plane split: the catalog pass resolves the same
            # cross-module island bindings the real pass does, so the export
            # table agrees on which definitions ride the island.
            lowerer._boxed_plane_split = program and _boxed.definitions_tier()
            # The island group: a unit of the group rides the island floor whole,
            # so the catalog pass must agree on the routing before the real pass.
            lowerer._boxed_island_unit = name in (island_group or set())
            lowerer._boxed_island_group = island_group or set()
            if bridge is not None:
                unit_bridge = bridge(path) if callable(bridge) else bridge
                lowerer.bridge = unit_bridge
                lowerer.call_site_facts = getattr(unit_bridge, "call_site_facts", None)
            module = lowerer.module(tree)
            exc_used = lowerer.exc_n - exc_n
            exc_n = lowerer.exc_n
            tset(found, name, _exports_of(name, lowerer))
            if lowerer.module_init and not thas(found[name], "__init__"):
                # The init entry is synthesized for every program module,
                # including a definition-only one: its body can still carry
                # the injected init calls of the modules it owns, so the
                # export table promises it unconditionally (issue #1890).
                tset(
                    found[name],
                    "__init__",
                    {
                        "kind": "func",
                        "ir_name": f"{name}.__init__",
                        "params": [],
                        "return": {"kind": "none"},
                    },
                )
            tset(found[name], "__all__", {"kind": "all", "names": _all_names(tree)})
            # A re-export in an `__init__.py` (`from .core import where`,
            # issue #405) makes the name part of the package's public surface,
            # so `from pkg import where` binds the way it does in CPython.
            for local, item in _reexports_of(name, tree, exports, is_package, lowerer._export_reads).items():
                if not thas(found[name], local):
                    tset(found[name], local, item)
            missed = _unexported_definitions(tree, lowerer, _items(module, "fences"))
            if missed:
                tset(failed, name, missed)
            tset(
                round_memo,
                name,
                _CatalogMemo(
                    reads=_export_entries_read(lowerer, exports),
                    exports=found[name],
                    failed=failed.get(name, {}),
                    exc_used=exc_used,
                    exc_base=exc_n - exc_used,
                ),
            )
        except Exception as exc:
            if not _note_unit_failure(unit_failures, path, exc):
                raise
    return found, failed, round_memo


_WHOLE_TABLE = "*"


# Shared with `coro.py`, which records its table-wide frame scan through
# `Lowerer._export_table` under this sentinel key.
WHOLE_TABLE = _WHOLE_TABLE


def _export_entries_read(
    lowerer: Lowerer, exports: dict[str, dict[str, dict[str, Any]]]
) -> dict[tuple[str, str | None], Any]:
    """The export-table entries the unit read, with the values it saw."""

    values: dict[tuple[str, str | None], Any] = {}
    for module, member in lowerer._export_reads:
        if module == _WHOLE_TABLE:
            # A table-wide scan (the coroutine frame search) saw everything,
            # so its recorded value is the whole table.
            values[(module, member)] = exports
            continue
        if member is None:
            # Every `(module, None)` read is a presence check (`is not None`),
            # so the recorded value is whether the module exported anything.
            values[(module, member)] = module in exports
            continue
        bucket = exports.get(module)
        values[(module, member)] = None if bucket is None else bucket.get(member)
    return values


def _catalog_entries_unchanged(cached: _CatalogMemo, exports: dict[str, dict[str, dict[str, Any]]]) -> bool:
    """Whether every entry the unit read still holds the value it saw."""

    return _reads_hold(cached.reads, exports)


def _reads_hold(reads: dict[tuple[str, str | None], Any], exports: dict[str, dict[str, dict[str, Any]]]) -> bool:
    """Whether every recorded export-table read still holds the value it saw."""

    for key, seen in reads.items():
        module, member = key
        if module == _WHOLE_TABLE:
            if exports != seen:
                return False
            continue
        bucket = exports.get(module)
        if member is None:
            now = module in exports
        elif bucket is None:
            now = None
        else:
            now = bucket.get(member)
        if now != seen:
            return False
    return True


def _exports_of(module_name: str, lowerer: Lowerer) -> dict[str, dict[str, Any]]:
    bucket: dict[str, dict[str, Any]] = {}
    for fn, sig in lowerer.sigs.items():
        params = sig[0]
        ret = sig[1]
        tset(
            bucket,
            fn,
            {
                "kind": "func",
                "ir_name": f"{module_name}.{fn}",
                "params": copy.deepcopy(params),
                "return": copy.deepcopy(ret),
            },
        )
    # boxed:begin
    # Refs #641: the export table carries the defining module's island plan.
    # A definition the module planned for the island has no lowered body in
    # the merged module, so a cross-module call site has to know that before
    # it lowers a call to a name that is not there. A definition whose
    # signature itself fenced (an unannotated parameter) has no `sigs` entry:
    # the plane split still needs it in the table, with the island flag and
    # no parameter types (the caller marshals its own argument values; the
    # island side receives them untyped).
    for fn in lowerer.island_fns:
        if fn in bucket:
            tset(bucket[fn], "island", True)
        else:
            tset(
                bucket,
                fn,
                {
                    "kind": "func",
                    "ir_name": f"{module_name}.{fn}",
                    "params": [],
                    "return": {"kind": "any"},
                    "island": True,
                },
            )
    # boxed:end
    for const_name, value in lowerer.constants.items():
        tset(bucket, const_name, {"kind": "const", "value": copy.deepcopy(value)})
    for class_name, info in lowerer.classes.items():
        if tget(info, "synthetic") or tget(info, "imported"):
            continue
        tset(bucket, class_name, {"kind": "class", "name": class_name, "info": _class_export(info)})
    # boxed:begin
    # An island class (issue #628) has no native body: the merged module
    # emits no class record for it, so a cross-module consumer cannot
    # resolve the name and the import fences at module level. That fence
    # routes the *importing* module's whole top level to the island
    # (Decision A), so one island class in a widely imported module drags
    # every consumer with it. The export table carries the class with the
    # island flag, the way it carries an island function (Refs #641): the
    # consumer binds the class across the boundary instead of refusing.
    for class_name in sorted(lowerer.island_classes):
        if class_name in bucket:
            continue
        tset(
            bucket,
            class_name,
            {
                "kind": "class",
                "name": class_name,
                "island": True,
                "module": module_name,
            },
        )
    # boxed:end
    # A module-level global that lives in a runtime slot (a list, a dict, a
    # threaded record) keeps one pointer for the process. A consumer in
    # another module reads it natively when the export table carries the
    # slot: the read is a `ps_global_get_*` on the defining module's
    # qualified key rather than a fence.
    for slot_name, slot in lowerer.global_slots.items():
        if not tget(slot, "active") or tget(slot, "island"):
            continue
        typ = tget(slot, "type")
        if typ is None or not _exportable_global_type(typ):
            continue
        tset(
            bucket,
            slot_name,
            {
                "kind": "global",
                "module": module_name,
                "name": slot_name,
                "type": copy.deepcopy(typ),
            },
        )
    # A re-export bound from a sibling (`from .core import where` in the
    # package `__init__.py`, issue #398): the name lands in `pkg_funcs`, so
    # it becomes the package's own export and `from pkg import where`
    # resolves the same way it does in CPython.
    for local, item in lowerer.pkg_funcs.items():
        if local not in bucket:
            tset(bucket, local, copy.deepcopy(item))
    # The class half of the re-export (`from .core import Thing` in the
    # package `__init__.py`, then `from pkg import Thing` in a consumer):
    # CPython resolves any name the module namespace carries, imported or
    # not. The install deep-copied the origin's export-shaped info into
    # `classes` with the imported flag, so the row re-exports under the
    # local alias the consumer spells.
    for local, canonical in lowerer.class_aliases.items():
        if local in bucket:
            continue
        info = lowerer.classes.get(canonical)
        if info is None or not tget(info, "imported") or tget(info, "synthetic"):
            continue
        tset(bucket, local, {"kind": "class", "name": canonical, "info": _class_export(info)})
    # Island classes never install a shape (there is no native body to
    # copy): the binding records the defining module as owner, and the
    # re-export carries that owner through so the consumer binds into the
    # correct island namespace rather than the re-exporting module's.
    for local, owner_cls in lowerer.island_floor_classes.items():
        if local in bucket:
            continue
        owner, cls = owner_cls
        tset(
            bucket,
            local,
            {
                "kind": "class",
                "name": cls,
                "island": True,
                "module": owner,
            },
        )
    return bucket


def _all_names(tree: ast.Module) -> list[str] | None:
    """The `__all__` a module declares, or None when it declares none.

    CPython's `from m import *` binds `m.__all__` when the module has one
    and every public name of the module otherwise.
    """

    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name) or target.id != "__all__":
                continue
            value = node.value
            if not isinstance(value, (ast.List, ast.Tuple)):
                return None
            names: list[str] = []
            for elt in value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    names.append(elt.value)
            return names
    return None


def _reexports_of(
    module_name: str,
    tree: ast.Module,
    exports: dict[str, dict[str, dict[str, Any]]],
    is_package: bool,
    reads: set[tuple[str, str | None]] | None = None,
) -> dict[str, dict[str, Any]]:
    """The names an `__init__.py` re-exports from a sibling module.

    A package's `__init__.py` is the package's public face: `from .core
    import where` makes `where` a name of the package, so `from certifi
    import where` binds it. The lowerer binds the name in the importing
    module, but the export table is what a consumer resolves against, so
    the alias is recorded here.

    The alias is a pointer, not a copy: the defining module still emits the
    function or class, and the entry keeps the defining module's
    `ir_name`. An alias chain (`pkg/__init__.py` re-exports from
    `pkg.sub`, whose own `__init__.py` re-exports again) resolves through
    the table the catalog fixpoint builds, so the chain lands in one pass
    per fixpoint round. The table entries it reads land in `reads` when
    the caller passes the catalog memo's tracking set.
    """

    if not is_package:
        return {}
    bucket: dict[str, dict[str, Any]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        base = _base_of(module_name, is_package, node.level)
        if base is None:
            continue
        if node.module:
            # `from .core import where`: the sibling module holds the name.
            source = ".".join([*base, *node.module.split(".")])
            for alias in node.names:
                if alias.name == "*":
                    # A star import re-exports what the source module's
                    # `__all__` picks, or every public name without one,
                    # like CPython's `from m import *`. The lowerer still
                    # fences the star import itself; the export table only
                    # records the re-export so `from pkg import name`
                    # binds the way it does in CPython.
                    declared = tget(exports.get(source, {}), "__all__", {})
                    names = tget(declared, "names") if isinstance(declared, dict) else None
                    for name, item in exports.get(source, {}).items():
                        if name == "__all__":
                            continue
                        if names is not None:
                            if name not in names:
                                continue
                        elif name.startswith("_"):
                            continue
                        if name not in bucket:
                            tset(bucket, name, copy.deepcopy(item))
                    continue
                item = _alias_item(exports, source, alias.name, reads)
                if item is not None:
                    bucket[alias.asname or alias.name] = item
            continue
        # `from . import core`: the name is the submodule itself.
        for alias in node.names:
            if alias.name == "*":
                continue
            source = ".".join([*base, alias.name])
            if reads is not None:
                reads.add((source, None))
            if source in exports:
                bucket[alias.asname or alias.name] = {"kind": "module", "module": source}
    return bucket


def _alias_item(
    exports: dict[str, dict[str, dict[str, Any]]],
    module: str,
    name: str,
    reads: set[tuple[str, str | None]] | None = None,
) -> dict[str, Any] | None:
    """The export `name` of `module`, or None when it is not exported.

    The entry is copied, so the alias carries the defining module's
    `ir_name`: the defining module still emits the function or class.
    """

    if reads is not None:
        reads.add((module, name))
    bucket: dict[str, dict[str, Any]] = {}
    if module in exports:
        bucket = exports[module]
    item: dict[str, Any] | None = None
    if name in bucket:
        item = bucket[name]
    if item is None:
        return None
    return copy.deepcopy(item)


def _exportable_global_type(typ: dict[str, Any]) -> bool:
    """A slot type a cross-module read can lower natively.

    The runtime registry keys values by the module-qualified name and stores
    str, int, Path, function pointers, pointer-class records and list/dict
    pointers. A global of any other type has no `ps_global_get_*` symbol,
    so exporting it would only move the fence to the consumer.
    """

    kind = _kind(typ)
    if kind in {"str", "int", "list", "dict", "func"}:
        return True
    if kind == "class" and tget(typ, "name") in PTR_CLASSES:
        return True
    return False


def _class_export(info: dict[str, Any]) -> dict[str, Any]:
    """Class shape without the AST node. The defining module still emits the class."""

    # The export table's rows are heterogeneous dicts, so every read of one
    # goes through a membership guard and a typed local: the guard proves
    # the key is there, the annotation proves the value's type.
    exported: dict[str, Any] = {}
    fields: list[dict[str, Any]] = []
    if thas(info, "fields"):
        raw_fields: list[dict[str, Any]] = tacc(info, "fields")
        for field in raw_fields:
            fields.append(field)
    tset(exported, "fields", fields)
    own_fields: list[dict[str, Any]] = []
    if thas(info, "own_fields"):
        raw_own: list[dict[str, Any]] = tacc(info, "own_fields")
        for field in raw_own:
            own_fields.append(field)
    tset(exported, "own_fields", own_fields)
    methods: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
    if thas(info, "methods"):
        raw_methods: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = tacc(info, "methods")
        for mname in raw_methods:
            tset(methods, mname, raw_methods[mname])
    tset(exported, "methods", methods)
    contract_methods: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
    if thas(info, "contract_methods"):
        raw_contracts: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = tacc(info, "contract_methods")
        for mname in raw_contracts:
            tset(contract_methods, mname, raw_contracts[mname])
    if contract_methods:
        tset(exported, "contract_methods", contract_methods)
    method_kind: dict[str, str] = {}
    if thas(info, "method_kind"):
        raw_kind: dict[str, str] = tacc(info, "method_kind")
        for mname in raw_kind:
            tset(method_kind, mname, raw_kind[mname])
    tset(exported, "method_kind", method_kind)
    method_owner: dict[str, str] = {}
    if thas(info, "method_owner"):
        raw_owner: dict[str, str] = tacc(info, "method_owner")
        for mname in raw_owner:
            tset(method_owner, mname, raw_owner[mname])
    tset(exported, "method_owner", method_owner)
    constants: dict[str, dict[str, Any]] = {}
    if thas(info, "constants"):
        raw_constants: dict[str, dict[str, Any]] = tacc(info, "constants")
        for cname in raw_constants:
            tset(constants, cname, raw_constants[cname])
    tset(exported, "constants", constants)
    runtime_attr_types: dict[str, dict[str, Any]] = {}
    if thas(info, "runtime_attr_types"):
        raw_runtime: dict[str, dict[str, Any]] = tacc(info, "runtime_attr_types")
        for aname in raw_runtime:
            tset(runtime_attr_types, aname, raw_runtime[aname])
    tset(exported, "runtime_attr_types", runtime_attr_types)
    cached_props: list[str] = []
    if thas(info, "cached_props"):
        raw_cached: list[str] = tacc(info, "cached_props")
        for cname in raw_cached:
            cached_props.append(cname)
    if cached_props:
        # The cached properties (issue #440): the read site on the consumer
        # side resolves to the defining module's accessor, and the hidden
        # slots ride the exported field list.
        tset(exported, "cached_props", cached_props)
    base: str = ""
    if thas(info, "base"):
        base = tacc(info, "base")
    tset(exported, "base", base)
    # The MRO list and the primary-base spine (issue #732): a consumer that
    # subclasses this class resolves an inherited method's owner through
    # `_emit_owner`, which walks the subclass's `mro` and asks each class on
    # it for its `chain`. Without the two here the consumer's copy of this
    # record has neither, so the owner resolves to the subclass itself and
    # the emitted `cls.{Sub}.{method}` has no body: the definer emits
    # `cls.{Base}.{method}`. The names are the lowered classes' own names,
    # so the list stays plain strings like `base`.
    mro: list[str] = []
    if thas(info, "mro"):
        raw_mro: list[str] = tacc(info, "mro")
        for cname in raw_mro:
            mro.append(cname)
    tset(exported, "mro", mro)
    chain: list[str] = []
    if thas(info, "chain"):
        # `chain` is the primary-base spine, a set in the class record; the
        # export row carries it sorted, so the round trip is deterministic.
        raw_chain: set[str] = tacc(info, "chain")
        for cname in sorted(raw_chain):
            chain.append(cname)
    tset(exported, "chain", chain)
    tset(exported, "imported", True)
    if tget(info, "protocol"):
        tset(exported, "protocol", True)
    if tget(info, "abstract_capable"):
        tset(exported, "abstract_capable", True)
    if thas(info, "abstract_methods"):
        tset(exported, "abstract_methods", list(tacc(info, "abstract_methods")))
    if tget(info, "generated_eq"):
        tset(exported, "generated_eq", True)
    if thas(info, "generated_init"):
        generated_init: str = tacc(info, "generated_init")
        tset(exported, "generated_init", generated_init)
    if thas(info, "exception"):
        tset(exported, "exception", True)
        exc_code: int = 0
        if thas(info, "exc_code"):
            exc_code = tacc(info, "exc_code")
        tset(exported, "exc_code", exc_code)
    if thas(info, "enum"):
        tset(exported, "enum", True)
        members: dict[str, str] = {}
        if thas(info, "members"):
            raw_members: dict[str, str] = tacc(info, "members")
            for mname in raw_members:
                tset(members, mname, raw_members[mname])
        tset(exported, "members", members)
    if thas(info, "coro"):
        # A coroutine frame class (issue #178, stage B). The consumer needs
        # the kind to tell a frame from a user class, and `coro_elem` (the
        # coroutine's result type) to know what the awaited value's type is.
        coro: str = tacc(info, "coro")
        tset(exported, "coro", coro)
    if thas(info, "coro_elem"):
        coro_elem: dict[str, Any] = tacc(info, "coro_elem")
        tset(exported, "coro_elem", copy.deepcopy(coro_elem))
    return exported


def _is_program_dir(root: Path) -> bool:
    """True when the directory is a program.

    Two shapes infer a program: a root ``__main__.py`` (the ``python DIR``
    and ``python -m DIR`` entry), or a root ``main.py`` with no
    ``__init__.py`` (``main.py`` plus sibling modules, the other R2 shape).
    A root ``__init__.py`` without either stays a library package.
    """

    root = root.resolve()
    if (root / "__main__.py").is_file() and not (root / "__init__.py").is_file():
        return True
    return (root / "main.py").is_file() and not (root / "__init__.py").is_file()


def _program_entry_file(root: Path) -> Path | None:
    """The inferred entry file: ``__main__.py`` first, then ``main.py``."""

    root = root.resolve()
    if (root / "__main__.py").is_file():
        return root / "__main__.py"
    if (root / "main.py").is_file() and not (root / "__init__.py").is_file():
        return root / "main.py"
    return None


def _entry_module_file(root: Path, module: str) -> Path:
    """The file of an explicitly named entry module (project mode).

    ``module`` is the console script's dotted module path relative to the
    project root; ``root`` here is the package directory the walk covers,
    so the tail of the path resolves inside it (``mylib.hello`` walked from
    ``src/mylib`` is ``hello.py``).
    """

    parts = module.split(".")
    # The walk root is the entry's package (`src/mylib` for `mylib.hello`),
    # so the module's own name is the tail of its path. A package entry
    # (`app` walked from `src/app`) is the root's own `__init__.py`.
    name = parts[-1]
    if (root / "__init__.py").is_file() and root.name == name:
        return root / "__init__.py"
    candidate = root / f"{name}.py"
    if candidate.is_file():
        return candidate
    package = root / name / "__init__.py"
    if package.is_file():
        return package
    raise IRError(f"entry module {module} not found in {root}")


def _importable_module_parts(parts: tuple[str, ...]) -> bool:
    """Whether path components can name one dotted module.

    The import system does not require identifiers: `importlib.import_module`
    resolves `pkg.unicode17-0-0` by exact path lookup even though the static
    `import` grammar cannot spell it (issue #2522). A component containing a
    dot is different: the importer splits it as a package separator, so the
    path cannot be named as one module.
    """

    return all(part and "." not in part for part in parts)


def _discoverable_module_parts(parts: tuple[str, ...]) -> bool:
    """Whether this compile may carry the module path in its import table.

    Non-identifier names cannot lower as compile-native symbols, so the
    analysis pipeline keeps the historical skip. The whole-program island
    lowers no such symbols and its finder looks names up exactly, so there
    they are payload modules like any other (issue #2522).
    """

    return _importable_module_parts(parts) and (all(part.isidentifier() for part in parts) or _boxed.force_island())


def _discover_sibling_units(script: Path) -> list[tuple[str, Path, bool]]:
    """The importable sibling modules beside one script file.

    `python main.py` puts the script's own directory at the head of
    `sys.path`, so the modules and packages beside the script resolve as
    plain imports. A single-file compile closes over the same set: the
    units are discovered structurally exactly like a dependency root, and
    the reach prune keeps the files the program never imports out of the
    graph. Two differences from the wheel rule, both parity with the
    interpreter: a file whose stem is not an identifier is not importable,
    so it is skipped rather than refused, and the script itself never
    joins (it lowers as `__main__`, never under its own stem).
    """

    units: list[tuple[str, Path, bool]] = []
    directory = script.parent
    if not directory.is_dir():
        return units
    script_resolved = script.resolve()
    for filename in sorted(os.listdir(str(directory))):
        # os.listdir keeps the scan in strings until a name is a plausible
        # importable unit. Sorting Path objects costs one pathlib comparison
        # chain per entry pair, and probing `<entry>/__init__.py` for every
        # non-Python artifact costs one stat per entry; crowded generated
        # trees made both dominate the whole compile (issue #2496).
        if filename.startswith(".") or filename == "__pycache__":
            continue
        if filename.endswith(".py"):
            stem = filename[:-3]
            if not _discoverable_module_parts((stem,)):
                continue
            if stem in ("__init__", "__main__"):
                # Package machinery, not an importable sibling: `__init__`
                # names the package body and `__main__` collides with the
                # entry module the script itself lowers as.
                continue
            if filename == script.name:
                continue
            path = directory / filename
            if path.resolve() == script_resolved:
                # A symlinked script under a second name still does not join
                # its own sibling closure. The plain same-name case skips
                # above without paying a resolve syscall.
                continue
            units.append((stem, path, False))
        elif _discoverable_module_parts((filename,)):
            # A name that cannot be a package is skipped before the package
            # probe. In a crowded directory this is what avoids one
            # filesystem stat per generated artifact.
            path = directory / filename
            if (path / "__init__.py").is_file():
                units.extend(_discover_dep_package(path, filename))
    return units


def _discover_dep_roots(roots: list[Path]) -> tuple[list[tuple[str, Path, bool]], list[dict[str, Any]]]:
    """The module units of the dependency source roots (issue #398).

    Each root is one unpacked pure wheel's import root (`deps.py` cache
    `src/<sha256>/`), so its top-level packages and modules import under
    their plain names, the way `sys.path` resolves them. A root that is not
    an identifier (a wheel shipping a non-identifier top-level name) is
    refused with PS3101. The discovery is structural, before any lowering:
    a wheel that cannot be named is refused whatever the program imports,
    while a module-level fence only refuses when the program reaches that
    module (issue #424, the pruning in `lower_directory`).
    """

    units: list[tuple[str, Path, bool]] = []
    for root in roots:
        root = root.resolve()
        if not root.is_dir():
            return [], [_dep_fence(f"dependency source root {root} does not exist")]
        for path in sorted(root.iterdir()):
            if path.name.startswith(".") or path.name == "__pycache__":
                continue
            if path.suffix == ".py":
                if not _discoverable_module_parts((path.stem,)):
                    return [], [_dep_name_fence(path.name)]
                units.append((path.stem, path, False))
            elif (path / "__init__.py").is_file():
                if not _discoverable_module_parts((path.name,)):
                    return [], [_dep_name_fence(path.name)]
                units.extend(_discover_dep_package(path, path.name))
    no_dep_fences: list[dict[str, Any]] = []
    return units, no_dep_fences


def _discover_dep_package(package_dir: Path, name: str) -> list[tuple[str, Path, bool]]:
    """The units of one dependency package, dotted under ``name``."""

    units: list[tuple[str, Path, bool]] = [(name, package_dir / "__init__.py", True)]
    for path in sorted(package_dir.rglob("*.py")):
        relative = path.relative_to(package_dir)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if path.name == "__init__.py":
            # An intermediate package is its own importable unit: a program
            # that imports `pkg.sub` (or reads `files("pkg.sub")`) binds the
            # package body the way CPython runs it, so the unit exists even
            # when nothing else inside it is reached.
            parts = relative.parts[:-1]
            if parts and _discoverable_module_parts(parts):
                units.append((".".join((name, *parts)), path, True))
            continue
        stem = relative.with_suffix("")
        if not _discoverable_module_parts(stem.parts):
            continue
        units.append((".".join((name, *stem.parts)), path, False))
    return units


def _dep_fence(message: str) -> dict[str, Any]:
    """A PS3101 refusal fence outside any source span."""

    return {"code": "PS3101", "message": message, "span": None, "function": None}


def _dep_name_fence(name: str) -> dict[str, Any]:
    return _dep_fence(
        f"{name} is not a valid module name (a dependency wheel ships a top-level name the compiler cannot import)"
    )


def _discover(
    root: Path,
    program_mode: bool = False,
    entry: str | None = None,
    prefix: str = "",
    exclude: frozenset[Path] | None = None,
) -> tuple[list[tuple[str, Path, bool]], list[str]]:
    """Find every module in the tree.

    A directory whose root holds ``__main__.py`` and no ``__init__.py`` is a
    program: that file is the entry point, and every sibling module is
    reachable under its plain name. Any other directory is a package, where
    the directory name is the module root and ``__main__.py`` is the
    ``python -m`` script. Outside the whole-program island it is not carried
    as an importable module.

    With ``program_mode`` the caller asked for the ``python -m pkg`` shape:
    the root ``__main__.py`` is the entry even when the directory is a
    package, and the modules keep the package namespace.

    With ``entry`` (project mode) the caller names the entry module by its
    path relative to the root. That module keeps its own dotted name (its
    relative imports resolve against it), and the tree keeps the package
    namespace.

    ``exclude`` is the report mode's drop list (issue #730): the coverage
    and assess reports name the files that cannot be analysed and lower
    the rest of the tree without them, instead of refusing the whole tree.
    When it is set, a tree whose every module is excluded yields no units
    instead of raising.
    """

    root = root.resolve()
    package = prefix or root.name
    program = program_mode or _is_program_dir(root)
    namespaced = program_mode and not _is_program_dir(root)
    if entry is not None:
        # A packaged console script keeps its package namespace (`pkg.mod`
        # under prefix `pkg`). A flat `main:main` project has no package at
        # all: its entry imports as plain `main`, not as `<root>.main`.
        namespaced = bool(prefix)
        program = True
        entry_file = _entry_module_file(root, entry)
    else:
        entry_file = _program_entry_file(root)
    if not package.isidentifier() and (prefix != "" or not program or namespaced):
        raise IRError(f"package directory {package} is not an identifier")
    found: list[tuple[str, Path, bool]] = []
    skipped: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if exclude is not None and path in exclude:
            continue
        relative = path.relative_to(root)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if program and entry is None and entry_file is not None and path == entry_file:
            # The program entry. It lowers as the `__main__` module.
            found.append(("__main__", path, False))
            continue
        stem = relative.with_suffix("")
        if not _discoverable_module_parts(stem.parts):
            # A filename stem with a dot cannot be addressed as one import
            # component, since the importer splits dots as package separators.
            skipped.append(relative.as_posix())
            continue
        if path.name == "__main__.py" and (len(relative.parts) == 1 or not _boxed.force_island()):
            # The root file is the `python -m` script rather than a sibling
            # import. Inside a package it is also the importable console-script
            # module `<pkg>.__main__`; the whole-program island can carry that
            # module without lowering it as a native symbol (issue #2509).
            skipped.append(relative.as_posix())
            continue
        if path.name == "__init__.py":
            parts = relative.parts[:-1]
            if program and not namespaced:
                # A program sub-package: `pkg/__init__.py` is the module
                # `pkg`, imported by its plain name.
                found.append((".".join(parts), path, True))
                continue
            name = ".".join((package, *parts)) if parts else package
            found.append((name, path, True))
            continue
        if program and not namespaced:
            # A program sibling is imported by its plain name.
            found.append((".".join(stem.parts), path, False))
            continue
        found.append(((".".join((package, *stem.parts))), path, False))
    if not found and exclude is None:
        raise IRError(f"no Python files in {root}")
    return found, skipped


def _discover_event(root: Path, units: list[tuple[str, Path, bool]], skipped: list[str]) -> None:
    """Emit the ``package.discover`` record: the root, the modules found, the files skipped."""
    fields: dict[str, Any] = {}
    tset(fields, "root", str(root.resolve()))
    tset(fields, "module_count", len(units))
    skipped_fields: dict[str, Any] = {}
    tset(skipped_fields, "count", len(skipped))
    tset(skipped_fields, "paths", skipped)
    tset(fields, "skipped", skipped_fields)
    emit_event("info", "package.discover", fields)


def _catalog_event(
    root: Path,
    units: list[tuple[str, Path, bool]],
    catalog_units: list[tuple[str, Path, bool]],
    exports: dict[str, dict[str, dict[str, Any]]],
    failed: dict[str, dict[str, dict[str, Any]]],
) -> None:
    """Emit the ``package.catalog`` record: the export table size and the failed definitions."""
    export_count = 0
    for bucket in exports.values():
        export_count += len(bucket)
    failed_count = 0
    for names in failed.values():
        failed_count += len(names)
    fields: dict[str, Any] = {}
    tset(fields, "root", str(root.resolve()))
    tset(fields, "unit_count", len(units) + len(catalog_units))
    tset(fields, "export_count", export_count)
    tset(fields, "failed_count", failed_count)
    emit_event("info", "package.catalog", fields)


def _plan_event(root: Path, reached: int, owners: dict[str, list[str]]) -> None:
    """Emit the ``package.plan`` record: the modules the import walk reached and the init owners."""
    owner_names: list[str] = []
    for name in owners:
        if owners[name]:
            owner_names.append(name)
    owner_fields: dict[str, Any] = {}
    tset(owner_fields, "count", len(owner_names))
    tset(owner_fields, "names", owner_names)
    fields: dict[str, Any] = {}
    tset(fields, "root", str(root.resolve()))
    tset(fields, "reached_count", reached)
    tset(fields, "init_owners", owner_fields)
    emit_event("info", "package.plan", fields)


def _skip_reason(relative: str) -> str:
    """The reason ``_discover`` skipped a file, without the note prefix."""

    if relative == "__main__.py" or relative.endswith("/__main__.py"):
        return "__main__.py is the python -m script, not an importable module"
    return "not an importable module name"


def _skip_note(root: Path, relative: str) -> str:
    return f"note: skipped {root.name}/{relative}; {_skip_reason(relative)}"


_NOT_EXPORTED = " is not exported by this package"


def _fence_ident(fence: dict[str, Any]) -> str:
    """The identity of a fence: its code, message and span, as one key.

    The key is the same five fields the tuple identity carried, joined with
    a NUL separator. A NUL cannot appear in a code, a message or a file
    name, so the join is unambiguous and two fences share a key exactly
    when the tuple identity made them equal.
    """

    code: str = _opt_str(fence, "code")
    message: str = _opt_str(fence, "message")
    span: dict[str, Any] = {}
    span_opt = _opt_span(fence)
    if span_opt is not None:
        span = span_opt
    file: str = _opt_str(span, "file")
    line: int = _opt_int(span, "line", 0)
    col: int = _opt_int(span, "col", 0)
    return code + "\x00" + message + "\x00" + file + "\x00" + str(line) + "\x00" + str(col)


def _promote_definition_fences(
    fences: list[dict[str, Any]], failed: dict[str, dict[str, dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Report the fence inside a class or function before the import that missed it."""

    by_qual = {f"{module}.{name}": fence for module, names in failed.items() for name, fence in names.items()}
    if not by_qual:
        return fences

    wanted: dict[str, str] = {}
    for fence in by_qual.values():
        wanted[_fence_ident(fence)] = "1"
    emitted: dict[str, str] = {}
    out: list[dict[str, Any]] = []
    for fence in fences:
        message: str = _opt_str(fence, "message")
        if message.endswith(_NOT_EXPORTED):
            defined = by_qual.get(message[: -len(_NOT_EXPORTED)])
            if defined is not None:
                mark = _fence_ident(defined)
                if mark not in emitted:
                    out.append(defined)
                    tset(emitted, mark, "1")
        mark = _fence_ident(fence)
        if mark in emitted and mark in wanted:
            continue
        out.append(fence)
        if mark in wanted:
            tset(emitted, mark, "1")
    return out


def _unexported_definitions(
    tree: ast.Module, lowerer: Lowerer, fences: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    exported = set(lowerer.sigs)
    for class_name, info in lowerer.classes.items():
        if tget(info, "synthetic") or tget(info, "imported"):
            continue
        exported.add(class_name)
    found: dict[str, dict[str, Any]] = {}
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if node.name in exported:
            continue
        start = node.lineno
        decorators = getattr(node, "decorator_list", None) or []
        if decorators:
            start = min(start, min(item.lineno for item in decorators))
        end = node.end_lineno or node.lineno
        inside: list[dict[str, Any]] = []
        for fence in fences:
            span = _opt_span(fence)
            if span is None:
                continue
            if start <= _opt_int(span, "line", 0) <= end:
                inside.append(fence)
        if inside:
            found[node.name] = inside[0]
    return found
