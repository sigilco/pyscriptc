"""Collect-all fence report behind `pyscriptc coverage`.

Lowering already keeps going after a fence inside a body, a class, or a module
statement. This module runs it on a file or a package tree, then classifies
each fence into a feature family, attaches a refactor hint and a code frame,
and groups the fences by the definition that holds them. It never changes how
`compile` treats a fence.
"""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyscriptc.classbase import BASE_KINDS
from pyscriptc.emit._ir import _items, _opt_int, _opt_str, _span_of
from pyscriptc.errors import IRError, format_diagnostic
from pyscriptc.fencefamilies import family_of
from pyscriptc.ffi_manifest import FfiManifest
from pyscriptc.imports import REQUIRES_LIBPYTHON
from pyscriptc.ir import IR_VERSION, SUBSET
from pyscriptc.lower import lower_file
from pyscriptc.package import _discover, _skip_note, _skip_reason, lower_directory
from pyscriptc.reflection import mechanism_of, routes_to_island
from pyscriptc.tacc import tacc, tget, thas, tset

SCHEMA_VERSION = 3

# A definition is routed by the fences inside it: island when one traces to
# runtime reflection, fenced when any other fence sits in it, native otherwise.
CAP_NATIVE = "native"
CAP_FENCED = "fenced"
CAP_ISLAND = "island"


def deps_run_deps(source: Path, *, cache_dir: Path | None = None) -> dict[str, Any]:
    """Indirection over `deps.run_deps` so tests can fake the resolver."""
    from pyscriptc import deps

    return deps.run_deps(source, cache_dir=cache_dir)


_HINTS: dict[str, str] = {
    "annotation-other": "Rewrite the annotation with int, float, bool, str, bytes, list, dict, tuple or a lowered "
    "class.",
    "async": "Async definitions do not lower. Use a synchronous definition.",
    "call-arity": "Match the lowered arity of the call.",
    "class-body": "Declare fields with an annotation and no value and set them in __init__.",
    "class-cascade": "Follows from a fence inside the class. Fix the class first.",
    "class-keywords": "Use one lowered base class and no class keywords such as metaclass.",
    "construct-other": "Rewrite the statement with lowered constructs.",
    "contextmanager": "The @contextmanager definition is blocked by an unrelated fence in the same module or "
    "uses contextlib forms that do not lower.",
    "decorators": "Remove the decorator or inline what it does. Only a closed set of decorators lowers.",
    "dynamic-annotation": "Annotate with the concrete type. Protocol, TypeVar, Callable and typing.Any do not lower; "
    "object and bare Any erase to the tagged dynamic value.",
    "enum": "Write the enum as integer constants in a plain class body.",
    "except-as": "Name a lowered exception and drop the `as` binding or the bare except.",
    "export-cascade": "Follows from a fence in the exporting module. Fix that definition first.",
    "fall-off-end": "End every path with a return or a raise.",
    "field-lookup": "Access only fields the class declares.",
    "forward-reference": "Define the class before use and write the annotation unquoted.",
    "generators": "The generator shape does not lower: yield inside try or with, a nested def, a lambda, a "
    "return value, or a generic resumable. Rewrite the body with lowered constructs.",
    "generic-alias": "Use list[T], dict[K, V] or tuple[...] in the signature instead of the abstract generic.",
    "import-cycle": "Two modules import each other. Break the cycle: move the shared code into a third "
    "module, or import the module that does not depend on the other one.",
    "import-table": "The imported module is outside the closed import table. Avoid it or wait for it to be queued.",
    "keyword-args": "Pass the arguments positionally.",
    "local-inference": "Add an annotation where the name is first assigned.",
    "module-assign": "A module assignment must be a constant the lowering can fold.",
    "module-statements": "Module scope holds imports, functions, classes and constant assignments only. Move the "
    "statement into a function.",
    "module-value": "A module is used as a value. Call its lowered functions instead.",
    "name-resolution": "The name is not a local, a parameter or a lowered global. Declare it or import it.",
    "non-latin1": "Use text without lone surrogates. A lone surrogate has no UTF-8 bytes and does not lower.",
    "operator": "Convert the operands to a supported type pair.",
    "optional-types": "Accept or return T and signal absence with a sentinel. Optional[T] needs the tagged-union epic.",
    "param-inference": "Annotate the parameter. Unannotated parameters need local type inference.",
    "parameter-forms": "Use plain positional parameters. Keyword-only, positional-only, *args and **kwargs do "
    "not lower.",
    "queued-stdlib": "The stdlib module is queued and not lowered yet.",
    "reflection": "Native code keeps no runtime type, signature or annotation table. Use the typed idiom "
    "the fence names, or let the definition route to the island lane.",
    "refused-dynamic-attrs": "Attribute access is resolved statically to declared fields, so the hook never runs. Use "
    "plain annotated fields and methods; `@property` getters lower.",
    "refused-finalizer": "Finalizer timing is unspecified and the runtime has no GC to call it. Use `with` and an "
    "explicit `close()`.",
    "return-inference": "Add a return annotation.",
    "type-mismatch": "Convert the operand explicitly.",
    "typing-value": "A typing name is used as a runtime value. Typing names steer the lowering; keep them in "
    "annotations.",
    "uninitialized-field": "Give the field an initial value in __init__ or at the assignment.",
    "unlowered-call": "Call a lowered function, or rewrite the call with lowered constructs.",
    "unlowered-type-name": "Replace the alias or imported name with a lowered type, or lower the class it names.",
    "value-type": "Use list[T], dict[K, V] or a lowered class for this annotation.",
    "with-as": "Use a lowered context manager without `as`, or open and close explicitly.",
}


def hint_for(family: str, message: str) -> str:
    known = _HINTS.get(family)
    if known is not None:
        if family == "param-inference":
            name = re.search(r"parameter (\S+) needs", message)
            if name is not None:
                group = name.group(1)
                if group is not None:
                    return f"Annotate parameter `{group}`. Unannotated parameters need local type inference."
        return known
    if family.startswith("stdlib:"):
        return f"Use a lowered attribute of {family.split(':', 1)[1]}, or hand-write the logic."
    return tacc(_HINTS, "construct-other")


def is_derived(family: str) -> bool:
    return family == "export-cascade" or family == "class-cascade"


@dataclass
class _Def:
    name: str
    kind: str
    line: int
    end_line: int
    body_line: int


def _definitions(tree: ast.AST) -> list[_Def]:
    found: list[_Def] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{child.name}"
                kind = "class" if isinstance(child, ast.ClassDef) else "function"
                body_line = child.body[0].lineno if child.body else child.lineno
                found.append(_Def(name, kind, child.lineno, child.end_lineno or child.lineno, body_line))
                walk(child, f"{name}.")
            else:
                walk(child, prefix)

    walk(tree, "")
    return found


def _innermost(defs: list[_Def], line: int) -> _Def | None:
    best: _Def | None = None
    for item in defs:
        if item.line <= line <= item.end_line and (best is None or item.line >= best.line):
            best = item
    return best


def _read(path: str, cache: dict[str, str | None]) -> str | None:
    if path not in cache:
        try:
            tset(cache, path, Path(path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            tset(cache, path, None)
    return cache[path]


def _parse_defs(path: str, sources: dict[str, str | None]) -> list[_Def]:
    """The definitions of one file, or none when the file cannot be parsed."""
    text = _read(path, sources)
    if text is None:
        return []
    try:
        return _definitions(ast.parse(text, filename=path))
    except SyntaxError:
        return []


def capabilities(module: dict[str, Any], files: list[str]) -> dict[str, Any]:
    """Per-file split of definitions into native, fenced and island routed.

    A definition is island when a fence inside it traces to runtime reflection
    (the message names the mechanism), fenced when any other fence sits inside
    it, and native otherwise. Module-level fences belong to no definition and
    are counted on their own. This reads the sources and the lowered fences
    only; it never lowers anything itself.
    """

    sources: dict[str, str | None] = {}
    fences_by_file: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for fence in _items(module, "fences"):
        span = _span_of(fence)
        bucket = fences_by_file[_opt_str(span, "file")]
        bucket.append(fence)
    paths: list[str] = []
    seen_paths: set[str] = set()
    for path_name in files:
        if path_name not in seen_paths:
            seen_paths.add(path_name)
            paths.append(path_name)
    extra_names: list[str] = [f for f in fences_by_file]
    for extra in sorted(extra_names):
        if extra not in seen_paths:
            seen_paths.add(extra)
            paths.append(extra)
    by_file: list[dict[str, Any]] = []
    totals = {
        "files": 0,
        "definitions": 0,
        "native": 0,
        "fenced": 0,
        "island": 0,
        "moduleFences": 0,
        "fences": 0,
    }
    all_codes: set[str] = set()
    all_mechanisms: set[str] = set()
    for path in paths:
        defs = _parse_defs(path, sources)
        local = fences_by_file.get(path, [])
        owned: dict[str, list[dict[str, Any]]] = {}
        for item in defs:
            owned[item.name] = []
        module_fences = 0
        for fence in local:
            owner = _innermost(defs, _opt_int(_span_of(fence), "line", 0))
            if owner is None:
                module_fences += 1
            else:
                owner_fences = owned[owner.name]
                owner_fences.append(fence)
        buckets: dict[str, int] = {"native": 0, "fenced": 0, "island": 0}
        for name in owned:
            inside = owned[name]
            if any(routes_to_island(_opt_str(fence, "message")) for fence in inside):
                tset(buckets, CAP_ISLAND, tacc(buckets, CAP_ISLAND) + (1))
            elif inside:
                tset(buckets, CAP_FENCED, tacc(buckets, CAP_FENCED) + (1))
            else:
                tset(buckets, CAP_NATIVE, tacc(buckets, CAP_NATIVE) + (1))
        codes = {_opt_str(fence, "code") for fence in local}
        mechanisms: set[str] = set()
        for fence in local:
            found = mechanism_of(_opt_str(fence, "message"))
            if found is not None:
                mechanisms.add(found)
        code_list: list[str] = [c for c in codes]
        mechanism_list: list[str] = [m for m in mechanisms]
        all_codes |= codes
        all_mechanisms |= mechanisms
        entry: dict[str, Any] = {}
        tset(entry, "file", path)
        tset(entry, "definitions", len(defs))
        tset(entry, "native", buckets[CAP_NATIVE])
        tset(entry, "fenced", buckets[CAP_FENCED])
        tset(entry, "island", buckets[CAP_ISLAND])
        tset(entry, "moduleFences", module_fences)
        tset(entry, "fences", len(local))
        tset(entry, "codes", sorted(code_list))
        tset(entry, "mechanisms", sorted(mechanism_list))
        by_file.append(entry)
        tset(totals, "files", tacc(totals, "files") + (1))
        for key in ("definitions", "native", "fenced", "island", "moduleFences", "fences"):
            value: int = entry[key]
            tset(totals, key, tacc(totals, key) + (value))
    totals_out: dict[str, Any] = {}
    for key in totals:
        tset(totals_out, key, totals[key])
    all_codes_list: list[str] = [c for c in all_codes]
    all_mechanisms_list: list[str] = [m for m in all_mechanisms]
    tset(totals_out, "codes", sorted(all_codes_list))
    tset(totals_out, "mechanisms", sorted(all_mechanisms_list))
    result: dict[str, Any] = {}
    tset(result, "byFile", by_file)
    tset(result, "totals", totals_out)
    return result


def _definition_capability(entries: list[dict[str, Any]], indexes: list[int]) -> str:
    inside = [entries[index] for index in indexes]
    if any(routes_to_island(tacc(entry, "message")) for entry in inside):
        return CAP_ISLAND
    if inside:
        return CAP_FENCED
    return CAP_NATIVE


def _unusable_files(root: Path) -> tuple[list[Path], list[dict[str, Any]]]:
    """The tree's files that cannot be analysed, each with the reason.

    A real package tree holds files the lowering cannot take: files the
    parser rejects and files a lowering pass crashes on (issue #730). The
    report drops them from the unit set and lists them instead of
    aborting, so the rest of the tree still scores. A file whose dotted
    name is not a chain of identifiers is not a failure: `_discover`
    skips it with a note, the way it skips a package `__main__.py`,
    because CPython cannot import it either (issue #764).
    """

    resolved = root.resolve()
    excluded: list[Path] = []
    failures: list[dict[str, Any]] = []
    for path in sorted(resolved.rglob("*.py")):
        relative = path.relative_to(resolved)
        if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
            continue
        if not all(part.isidentifier() for part in relative.with_suffix("").parts):
            continue
        reason = ""
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError, UnicodeDecodeError, ValueError) as exc:
            reason = str(exc)
        if reason:
            excluded.append(path)
            failures.append({"file": str(path), "reason": reason})
    return excluded, failures


def _empty_module(target: Path) -> dict[str, Any]:
    """A module with no units: the report reads fences and totals from it."""

    module: dict[str, Any] = {
        "irVersion": IR_VERSION,
        "subset": SUBSET,
        "sourceFile": str(target),
        "functions": [],
        "classes": [],
        "fences": [],
    }
    return module


def _lower(
    target: Path, bridge: Any = None, ffi: list[FfiManifest] | None = None, exclude: frozenset[Path] | None = None
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    from pyscriptc.config import load_config

    config = load_config(target)
    if target.is_dir():
        excluded, failures = _unusable_files(target)
        # lower_directory's drop list is exact file paths, so a user-given
        # exclude directory expands to the files under it here.
        expanded: set[Path] = set(excluded)
        for item in exclude or ():
            if item.is_dir():
                expanded.update(item.rglob("*.py"))
            else:
                expanded.add(item)
        exclude = frozenset(expanded) if expanded else None
        unit_failures: list[dict[str, Any]] = []
        module, _ = lower_directory(
            target, bridge=bridge, ffi=ffi, config=config, exclude=exclude, unit_failures=unit_failures
        )
        failed_paths = {tacc(item, "file") for item in unit_failures}
        resolved = target.resolve()
        units, skipped = _discover(target, exclude=exclude)
        files = [str(path) for _, path, _ in units if str(path) not in failed_paths]
        skipped_files = [
            {
                "file": str(resolved / relative),
                "reason": _skip_reason(relative),
                "note": _skip_note(resolved, relative),
            }
            for relative in skipped
        ]
        failures.extend(unit_failures)
        failures.sort(key=lambda item: tacc(item, "file"))
        return module, files, failures, skipped_files
    if target.is_file():
        if bridge is not None and not hasattr(bridge, "inferred_type"):
            bridge = bridge.for_file(target)
        try:
            module, _ = lower_file(str(target), bridge=bridge, ffi=ffi, config=config)
        except Exception as exc:
            return _empty_module(target), [str(target)], [{"file": str(target), "reason": str(exc)}], []
        return module, [str(target)], [], []
    raise IRError(f"source not found: {target}")


def _policy_entries(target: Path) -> dict[str, dict[str, Any]]:
    """The `[tool.pyscriptc.imports]` island entries, keyed by import name.

    The policy table is the only route to the island lane, so a coverage
    report can name that route before the resolver has anything to say: an
    island policy entry is the user's opt-in, not a classifier guess. The
    `*` key stands for every import the table does not name.
    """

    from pyscriptc.config import load_config

    config = load_config(target)
    entries: dict[str, dict[str, Any]] = {}
    hint = f"island lane: {REQUIRES_LIBPYTHON}; the binary links the host interpreter"
    for name, lane in config.imports.items():
        if lane != "island":
            continue
        key = "*" if name == "*" else name.lower()
        tset(entries, key, {"distribution": "", "lane": "island", "hint": hint, "policy": name})
    return entries


def _dependency_map(target: Path) -> dict[str, dict[str, Any]]:
    """The recorded import-name map of the target's locked dependencies.

    Read from the unpacked wheels' `.imports` records (issue #408). A target
    that needs no resolution (`depsource.activation`) has nothing to read, and
    a resolution failure is not a coverage failure. The
    `[imports]` island policy entries are merged last and win, because they
    are the only route that lane has.
    """

    from pyscriptc import depsource

    mapping: dict[str, dict[str, Any]] = {}
    report: dict[str, Any] | None = None
    try:
        if depsource.activation(target) is not None:
            report = deps_run_deps(target, cache_dir=None)
    except Exception:
        pass
    if report is not None:
        mapping = _wheel_map(report)
    mapping.update(_policy_entries(target))
    return mapping


def _wheel_map(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The import-name map of a deps report (unpacked wheels, issue #408)."""

    from pyscriptc.deps import UNKNOWN_IMPORT_NAMES

    mapping: dict[str, dict[str, Any]] = {}
    packages: list[dict[str, Any]] = tacc(report, "packages")
    for package in packages:
        dist_name: str = tacc(package, "name")
        module = str(dist_name).lower().replace("-", "_").replace(".", "_")
        names: list[str] = []
        if thas(package, "import_names"):
            names = tacc(package, "import_names")
        lane_name: str = tacc(package, "lane")
        hint_text: str = tacc(package, "hint")
        if not names:
            tset(
                mapping,
                module,
                {
                    "distribution": dist_name,
                    "lane": lane_name,
                    "hint": hint_text,
                    "importNames": UNKNOWN_IMPORT_NAMES,
                },
            )
            continue
        for name in names:
            mapping[name.lower()] = {
                "distribution": dist_name,
                "lane": lane_name,
                "hint": hint_text,
            }
    return mapping


def build_report(
    target: Path, bridge: Any = None, ffi: list[FfiManifest] | None = None, exclude: frozenset[Path] | None = None
) -> dict[str, Any]:
    """The coverage report of a file or package tree.

    `ffi` holds the loaded extern manifests of the compile being measured, so
    an import a manifest binds lowers here the way it does there.
    """

    # N2 (issue #1308): the coverage pass lowers under the default island
    # routing so a closed-table import is reported as a routing fact, not as
    # a fence the tree is punished for. The advisory note rides the same
    # fence record with a `note` flag; `assess` reads it.
    from pyscriptc.stdlib_queue import island_policy as _island_policy

    with _island_policy([], default=True):
        module, files, failed_files, skipped_files = _lower(target, bridge, ffi, exclude)
    known = _dependency_map(target)
    sources: dict[str, str | None] = {}
    trees: dict[str, list[_Def]] = {}
    total_defs: dict[str, int] = {}
    for path in files:
        defs = _parse_defs(path, sources)
        tset(trees, path, defs)
        tset(total_defs, path, len(defs))

    seen: set[tuple[Any, ...]] = set()
    entries: list[dict[str, Any]] = []
    raw = sorted(
        _items(module, "fences"),
        key=lambda f: (
            _opt_str(_span_of(f), "file"),
            _opt_int(_span_of(f), "line", 0),
            _opt_int(_span_of(f), "col", 0),
            _opt_str(f, "code"),
        ),
    )
    for fence in raw:
        span = _span_of(fence)
        code = _opt_str(fence, "code")
        message = _opt_str(fence, "message")
        path = _opt_str(span, "file")
        line = _opt_int(span, "line", 0)
        col = _opt_int(span, "col", 0)
        key = (code, path, line, col, message)
        if key in seen:
            continue
        seen.add(key)
        text = _read(path, sources)
        defs = trees.get(path, [])
        owner = _innermost(defs, line)
        family = family_of(code, message)
        lines = text.splitlines() if text else []
        statement = lines[line - 1].strip() if 1 <= line <= len(lines) else ""
        entries.append(
            _annotate(
                {
                    "code": code,
                    "message": message,
                    "family": family,
                    "derived": is_derived(family),
                    "file": path,
                    "line": line,
                    "col": col,
                    "endLine": _opt_int(span, "endLine", 0),
                    "endCol": _opt_int(span, "endCol", 0),
                    "definition": owner.name if owner else None,
                    "statement": statement,
                    "frame": format_diagnostic(fence, text),
                    "hint": hint_for(family, message),
                    # The class-base census (issue #1313): present only on
                    # the fences the lowerer raised on a class base.
                    "baseExpression": _opt_str(fence, "baseExpression"),
                    "baseModule": _opt_str(fence, "baseModule"),
                    "baseKind": _opt_str(fence, "baseKind"),
                },
                known,
            )
        )

    # Issue #1866 piece (c): the name-resolution cascade marks derived fences
    # at emission time. The compile output already collapses consequences onto
    # their roots through the shared partition; the coverage pass runs the same
    # partition so its headline counts split roots from derived symptoms the
    # same way, instead of the family-only approximation (`export-cascade` /
    # `class-cascade`) that missed the dominant "not a local or parameter"
    # cascade. A fence the partition attaches to a root is derived; the family
    # rule still applies to whatever the partition leaves unattached.
    def _read_source(file_path: str | None) -> str:
        if file_path in sources:
            text0 = sources[file_path]
            if text0:
                return str(text0)
        try:
            return open(str(file_path), encoding="utf-8").read() if file_path else ""
        except OSError:
            return ""

    from pyscriptc.lower import _partition_cascade

    consequence_keys: set[tuple[Any, ...]] = set()
    for _root, consequences, _stopped in _partition_cascade(raw, _read_source):
        for cons in consequences:
            cspan = _span_of(cons)
            consequence_keys.add(
                (
                    _opt_str(cons, "code"),
                    _opt_str(cspan, "file"),
                    _opt_int(cspan, "line", 0),
                    _opt_int(cspan, "col", 0),
                    _opt_str(cons, "message"),
                )
            )
    for entry in entries:
        ekey = (
            tacc(entry, "code"),
            tacc(entry, "file"),
            tacc(entry, "line"),
            tacc(entry, "col"),
            tacc(entry, "message"),
        )
        if ekey in consequence_keys:
            tset(entry, "derived", True)

    by_def: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, entry in enumerate(entries):
        if tacc(entry, "definition") is not None:
            by_def[(tacc(entry, "file"), tacc(entry, "definition"))].append(index)
    definitions: list[dict[str, Any]] = []
    for (path, name), indexes in sorted(by_def.items()):
        owner = next(d for d in trees[path] if d.name == name)
        # A fence between the def line and the first body line sits in the signature or header.
        header = any(tacc(entries[i], "line") < owner.body_line for i in indexes)
        definitions.append(
            {
                "file": path,
                "name": name,
                "kind": owner.kind,
                "line": owner.line,
                "fences": indexes,
                "rootCause": indexes[0],
                "bodyAnalyzed": not header,
                "capability": _definition_capability(entries, indexes),
            }
        )
    module_fences = [i for i, e in enumerate(entries) if tacc(e, "definition") is None]

    return {
        "schemaVersion": SCHEMA_VERSION,
        "target": str(target),
        "summary": _summary(
            entries, definitions, files, total_defs, _island_imports(target, known), failed_files, skipped_files
        ),
        "fences": entries,
        "definitions": definitions,
        "moduleFences": module_fences,
        "capabilities": capabilities(module, files),
        "chain": _chain(entries, definitions),
        "failedFiles": failed_files,
        "skippedFiles": skipped_files,
        "notes": _island_notes(module),
    }


def _island_notes(module: dict[str, Any]) -> list[dict[str, Any]]:
    """The advisory notes the lowering recorded, as structured records.

    N2 (issue #1308): a closed-table refusal that is a fact about a library
    is a note, not a fence. The note names the import and the routing, so
    `assess` can report it without the build stopping.
    """

    notes: list[dict[str, Any]] = []
    for text in tget(module, "_notes", []) or []:
        raw: str = str(text)
        match = re.search(r"note: PS2002 \(([^)]+)\):", raw)
        if match is None:
            continue
        notes.append({"code": "PS2002", "name": match.group(1), "message": raw})
    return notes


def _annotate(entry: dict[str, Any], known: dict[str, dict[str, str]]) -> dict[str, Any]:
    """One fence entry, named after the distribution when the map knows it.

    A PS2002 fence on an import a locked distribution provides (`import
    yaml` with PyYAML locked) carries `dependency`: the distribution, its
    lane and the lane hint, so the report says what to do about it instead
    of a bare "not in the closed import table". An ambiguous name says so
    and lists the claimants.
    """

    message: str = tacc(entry, "message")
    entry_code: str = tacc(entry, "code")
    if entry_code != "PS2002" or not thas(message, "is not in the closed import table"):
        return entry
    for name in message.split():
        candidate = name
        while candidate and candidate[0] in ".,:;'\"()[]":
            candidate = candidate[1:]
        while candidate and candidate[-1] in ".,:;'\"()[]":
            candidate = candidate[:-1]
        found: dict[str, str] | None = known.get(candidate)
        if found is None:
            found = known.get(candidate.lower())
        if found is None:
            found = known.get(candidate.split(".", 1)[0].lower())
        if found is None:
            found = tget(known, "*")
        if found is None:
            continue
        tset(entry, "dependency", found)
        where: str = ""
        if tget(found, "policy") is not None:
            policy_name: str = tacc(found, "policy")
            where = (
                f" ({candidate} is on the island lane ({REQUIRES_LIBPYTHON}); "
                f"the per-import policy {policy_name!r} routes it and the binary links the host interpreter)"
            )
        else:
            dist_name: str = tacc(found, "distribution")
            lane_name: str = tacc(found, "lane")
            hint_text: str = tacc(found, "hint")
            where = f" ({dist_name} provides {candidate}, on the {lane_name} lane: {hint_text})"
        ambiguous: str | None = tget(found, "ambiguous")
        if ambiguous:
            where = f" ({candidate} is claimed by more than one locked distribution: {ambiguous})"
        tset(entry, "message", message + where)
        frame_text: str = tacc(entry, "frame")
        new_message: str = tacc(entry, "message")
        tset(entry, "frame", frame_text.replace(message, new_message))
        break
    return entry


def _island_imports(target: Path, known: dict[str, dict[str, Any]]) -> list[str]:
    """The imports the policy table routes to the island, sorted and unique.

    Read from the source tree rather than from the fences, so the summary
    answers "does this program need libpython?" even when the import is not
    fenced today (a `compile` row that the lowering binds never fences).
    """

    from pyscriptc.imports import collect_imports

    own = target.name if target.is_dir() else ""
    found: list[str] = []
    for site in collect_imports(target):
        name: str = tacc(site, "name")
        level: int = tacc(site, "level")
        if not name or level > 0 or name.split(".", 1)[0] == own:
            continue
        root: str = name.split(".", 1)[0]
        entry: dict[str, Any] | None = known.get(name.lower())
        if entry is None:
            entry = known.get(root.lower())
        if entry is None:
            entry = tget(known, "*")
        if entry is None:
            continue
        lane_value: str = tacc(entry, "lane")
        if lane_value != "island":
            continue
        if name not in found:
            found.append(name)
    return sorted(found)


def _class_base_census(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The per-kind census of the class-base fences (issue #1313).

    A fence the lowerer raised on a class base carries its resolved base
    expression and its census kind, so the report counts the bases by the
    kind the design note ranks them in. The row per kind holds the fence
    count and the distinct base spellings seen, so the ranking reads what
    to lower next, not just how much of it there is.
    """

    counts: dict[str, int] = {}
    spellings: dict[str, set[str]] = {}
    total = 0
    for entry in entries:
        kind = tget(entry, "baseKind")
        if not kind:
            continue
        total += 1
        tset(counts, kind, counts.get(kind, 0) + 1)
        expression = tget(entry, "baseExpression") or ""
        bucket = spellings.setdefault(kind, set())
        if expression:
            bucket.add(expression)
    rows: dict[str, dict[str, Any]] = {}
    for kind in BASE_KINDS:
        count = counts.get(kind, 0)
        if not count:
            continue
        tset(rows, kind, {"fences": count, "bases": sorted(spellings.get(kind) or set())})
    return rows


def _summary(
    entries: list[dict[str, Any]],
    definitions: list[dict[str, Any]],
    files: list[str],
    total_defs: dict[str, int],
    island_imports: list[str],
    failed_files: list[dict[str, Any]],
    skipped_files: list[dict[str, Any]],
) -> dict[str, Any]:
    fences_by_family: dict[str, int] = {}
    code_counts: dict[str, int] = {}
    root_fences = 0
    for e in entries:
        family: str = tacc(e, "family")
        code: str = tacc(e, "code")
        entry_derived: bool = tacc(e, "derived")
        tset(fences_by_family, family, fences_by_family.get(family, 0) + 1)
        tset(code_counts, code, code_counts.get(code, 0) + 1)
        if not entry_derived:
            root_fences += 1
    total_definitions = sum(total_defs.values())
    fenced_definitions = len(definitions)
    sorted_codes: list[str] = sorted([c for c in code_counts])
    by_code: dict[str, int] = {}
    for code in sorted_codes:
        tset(by_code, code, code_counts[code])
    family_rows: list[tuple[str, int]] = []
    for family in fences_by_family:
        family_rows.append((family, fences_by_family[family]))
    row_count: int = len(family_rows)
    for i in range(row_count - 1):
        for j in range(row_count - 1 - i):
            left_row: tuple[str, int] = family_rows[j]
            right_row: tuple[str, int] = family_rows[j + 1]
            left_count: int = left_row[1]
            right_count: int = right_row[1]
            swap_rows = False
            if left_count != right_count:
                swap_rows = left_count < right_count
            else:
                left_family: str = left_row[0]
                right_family: str = right_row[0]
                swap_rows = left_family > right_family
            if swap_rows:
                tset(family_rows, j, right_row)
                family_rows[j + 1] = left_row
    by_family: dict[str, Any] = {}
    for family, count in family_rows:
        tset(by_family, family, _family_capability(count, family))
    result: dict[str, Any] = {}
    tset(result, "files", len(files))
    tset(result, "filesFailed", len(failed_files))
    tset(result, "filesSkipped", len(skipped_files))
    tset(result, "definitions", total_definitions)
    tset(result, "nativeDefinitions", max(0, total_definitions - fenced_definitions))
    tset(result, "fencedDefinitions", fenced_definitions)
    tset(result, "fences", len(entries))
    tset(result, "rootFences", root_fences)
    tset(result, "requiresLibpython", bool(island_imports))
    tset(result, "islandImports", island_imports)
    tset(result, "byCode", by_code)
    tset(result, "byFamily", by_family)
    census = _class_base_census(entries)
    tset(result, "classBaseTotal", sum(tacc(row, "fences") for row in census.values()))
    tset(result, "classBases", census)
    return result


def _family_capability(count: int, family: str) -> dict[str, Any]:
    row: dict[str, Any] = {}
    tset(row, "fences", count)
    tset(row, "derived", is_derived(family))
    return row


def _chain_row_less(left: dict[str, Any], right: dict[str, Any]) -> bool:
    left_unblocked: int = tacc(left, "definitionsUnblocked")
    right_unblocked: int = tacc(right, "definitionsUnblocked")
    left_fences: int = tacc(left, "fences")
    right_fences: int = tacc(right, "fences")
    left_family: str = tacc(left, "family")
    right_family: str = tacc(right, "family")
    if left_unblocked != right_unblocked:
        return left_unblocked < right_unblocked
    if left_fences != right_fences:
        return left_fences < right_fences
    return left_family > right_family


def _chain_row(family: str, fence_count: int, unblocked: int, left: int) -> dict[str, Any]:
    row: dict[str, Any] = {}
    tset(row, "family", family)
    tset(row, "fences", fence_count)
    tset(row, "definitionsUnblocked", unblocked)
    tset(row, "rootFencesLeft", left)
    return row


def _chain(entries: list[dict[str, Any]], definitions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per family: how many definitions it alone blocks, and how many root fences stay if it is fixed."""
    root_total = 0
    root_by_family: dict[str, int] = {}
    for e in entries:
        entry_derived: bool = tacc(e, "derived")
        if entry_derived:
            continue
        root_total += 1
        family: str = tacc(e, "family")
        tset(root_by_family, family, root_by_family.get(family, 0) + 1)
    alone: Counter[str] = Counter()
    for definition in definitions:
        families: set[str] = set()
        def_fences: list[int] = tacc(definition, "fences")
        for i in def_fences:
            fence_entry: dict[str, Any] = entries[i]
            fence_derived: bool = tacc(fence_entry, "derived")
            if not fence_derived:
                fence_family: str = tacc(fence_entry, "family")
                families.add(fence_family)
        if len(families) == 1:
            alone[next(iter(families))] += 1
    chain: list[dict[str, Any]] = [
        _chain_row(family, count, alone[family], root_total - count) for family, count in root_by_family.items()
    ]
    chain_count: int = len(chain)
    for i in range(chain_count - 1):
        for j in range(chain_count - 1 - i):
            if _chain_row_less(chain[j], chain[j + 1]):
                tmp_row: dict[str, Any] = chain[j]
                tset(chain, j, chain[j + 1])
                chain[j + 1] = tmp_row
    return chain


def render_text(report: dict[str, Any]) -> str:
    summary: dict[str, Any] = tacc(report, "summary")
    report_target: str = tacc(report, "target")
    summary_fences: int = tacc(summary, "fences")
    summary_root: int = tacc(summary, "rootFences")
    summary_fenced_defs: int = tacc(summary, "fencedDefinitions")
    summary_definitions: int = tacc(summary, "definitions")
    summary_native_defs: int = tacc(summary, "nativeDefinitions")
    parts: list[str] = [
        f"{report_target}: {summary_fences} fences "
        f"({summary_root} root) in {summary_fenced_defs} of {summary_definitions} definitions "
        f"({summary_native_defs} native)"
    ]
    report_caps: dict[str, Any] = tacc(report, "capabilities")
    cap: dict[str, Any] = tacc(report_caps, "totals")
    cap_native: int = tacc(cap, "native")
    cap_fenced: int = tacc(cap, "fenced")
    cap_island: int = tacc(cap, "island")
    cap_definitions: int = tacc(cap, "definitions")
    cap_files: int = tacc(cap, "files")
    parts.append(
        f"capability: {cap_native} native, {cap_fenced} fenced, {cap_island} island "
        f"definitions of {cap_definitions} ({cap_files} files)"
    )
    class_bases: dict[str, Any] = tget(summary, "classBases") or {}
    if class_bases:
        class_base_total: int = tget(summary, "classBaseTotal") or 0
        parts.append(f"class bases by kind: {class_base_total} fenced")
        for kind, row in class_bases.items():
            kind_fences: int = tacc(row, "fences")
            bases: list[str] = tacc(row, "bases")
            shown = ""
            if bases:
                shown = " (" + ", ".join(bases[:6]) + (f", +{len(bases) - 6} more" if len(bases) > 6 else "") + ")"
            parts.append(f"  {kind}: {kind_fences}{shown}")
    by_file: list[dict[str, Any]] = tacc(report_caps, "byFile")
    for item in by_file:
        item_fences: int = tacc(item, "fences")
        item_definitions: int = tacc(item, "definitions")
        if not (item_fences or item_definitions):
            continue
        item_native: int = tacc(item, "native")
        item_fenced_cap: int = tacc(item, "fenced")
        item_island: int = tacc(item, "island")
        item_file: str = tacc(item, "file")
        item_mechanisms: list[str] = tacc(item, "mechanisms")
        mechanisms = ""
        if item_mechanisms:
            mechanisms = ", reflection: " + ", ".join(item_mechanisms)
        parts.append(
            f"  {item_file}: {item_native} native, {item_fenced_cap} fenced, {item_island} island "
            f"of {item_definitions} definitions, {item_fences} fences{mechanisms}"
        )
    failed: list[dict[str, Any]] = []
    if thas(report, "failedFiles"):
        failed = tacc(report, "failedFiles")
    if failed:
        parts.append(f"could not analyse {len(failed)} file(s):")
        for item in failed:
            fail_file: str = tacc(item, "file")
            fail_reason: str = tacc(item, "reason")
            parts.append(f"  {fail_file}: {fail_reason}")
    skipped: list[dict[str, Any]] = []
    if thas(report, "skippedFiles"):
        skipped = tacc(report, "skippedFiles")
    for item in skipped:
        note_text: str = tacc(item, "note")
        parts.append(note_text)
    entries: list[dict[str, Any]] = tacc(report, "fences")
    for entry in entries:
        frame: str = tacc(entry, "frame")
        entry_family: str = tacc(entry, "family")
        entry_derived: bool = tacc(entry, "derived")
        entry_definition: str | None = tacc(entry, "definition")
        entry_hint: str = tacc(entry, "hint")
        parts.append(frame)
        owner = entry_definition or "<module>"
        parts.append(f"  family: {entry_family}{' (derived)' if entry_derived else ''}  in: {owner}")
        parts.append(f"  hint: {entry_hint}")
    chain_all: list[dict[str, Any]] = tacc(report, "chain")
    chain_items = chain_all[:10]
    if chain_items:
        parts.append("blockers, most definitions first:")
        for item in chain_items:
            item_family: str = tacc(item, "family")
            item_fences: int = tacc(item, "fences")
            item_unblocked: int = tacc(item, "definitionsUnblocked")
            item_left: int = tacc(item, "rootFencesLeft")
            parts.append(
                f"  {item_family}: {item_fences} fences, "
                f"fixing it unblocks {item_unblocked} definitions "
                f"and leaves {item_left} more root fences"
            )
    return "\n".join(parts)
