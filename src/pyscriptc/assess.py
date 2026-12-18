"""`pyscriptc assess PATH`: evaluate a script, library or app for native gains and island routes.

Throws pyscriptc at any Python script, library or app. Per-file lowering status,
fences grouped by root cause with the nearest typed idiom, per-import ladder
classification, overall native vs island vs blocked shares, island routing lines
for what does not compile, and measured speedups with `--bench` and receipts with
`--verify` on compilable entry points.
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from pyscriptc import boundary, coverage, imports, stdlib_queue, verify
from pyscriptc.emit._ir import _str_map
from pyscriptc.errors import IRError
from pyscriptc.ffi_manifest import FfiManifest
from pyscriptc.reflection import mechanism_of, routes_to_island
from pyscriptc.tacc import tacc, tget, thas, tset

SCHEMA_VERSION = 1
DEFAULT_TOP_N = 3

STATUS_FULLY = "fully"
STATUS_PARTLY = "partly"
STATUS_REFUSED = "refused"
STATUS_SKIPPED = "skipped"

ROOT_REFLECTION = "reflection"
ROOT_UNTYPED_IMPORT = "untyped-import"
ROOT_UNSUPPORTED = "unsupported-construct"


def is_stdlib_partial(fence: dict[str, Any]) -> bool:
    """Return True if fence is an unlowered attribute of a partially lowered stdlib module."""
    message: str = tget(fence, "message", "")
    family: str = tget(fence, "family", "")
    return thas(message, "is not in the lowered subset of") or (
        family.startswith("stdlib:") and family != "queued-stdlib"
    )


def root_cause_of(fence: dict[str, Any]) -> str:
    """Classify a fence into reflection culprit, untyped import, or unsupported construct."""
    message: str = tget(fence, "message", "")
    family: str = tget(fence, "family", "")
    code: str = tget(fence, "code", "")

    if routes_to_island(message) or family == "reflection" or mechanism_of(message) is not None:
        return ROOT_REFLECTION

    if is_stdlib_partial(fence):
        return ROOT_UNSUPPORTED

    if (
        family in ("import-table", "queued-stdlib")
        or thas(fence, "dependency")
        or thas(message, "is not in the closed import table")
        or (
            code == "PS2002"
            and (thas(message, "import ") or thas(message, "circular import") or thas(message, "is not exported"))
        )
    ):
        return ROOT_UNTYPED_IMPORT

    return ROOT_UNSUPPORTED


def nearest_typed_idiom(fence: dict[str, Any]) -> str | None:
    """Extract the nearest typed idiom if one exists for this fence."""
    message: str = tget(fence, "message", "")
    if thas(message, "typed idiom: "):
        return message.split("typed idiom: ", 1)[1].strip()
    hint: str = tget(fence, "hint", "")
    if hint:
        return hint
    return None


def _extract_import_name(fence: dict[str, Any]) -> str:
    """Extract the import name from an import fence."""
    dependency: dict[str, str] = tget(fence, "dependency", {})
    if tget(dependency, "distribution"):
        return str(tacc(dependency, "distribution"))
    if tget(dependency, "policy"):
        return str(tacc(dependency, "policy"))

    statement: str = tget(fence, "statement", "")
    if statement:
        try:
            tree = ast.parse(statement)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    if node.names:
                        return node.names[0].name.split(".")[0]
                elif isinstance(node, ast.ImportFrom):
                    if node.level and node.level > 0:
                        # Relative imports stay inside the assessed package
                        return ""
                    if node.module:
                        return node.module.split(".")[0]
        except Exception:
            pass

    message: str = tget(fence, "message", "")
    match = re.search(r"([\w.]+)\s+is not in the closed import table", message)
    if match:
        matched: str = match.group(1) or ""
        return matched.split(".")[0]
    return ""


def _target_package_roots(target: Path, target_files: list[str]) -> set[str]:
    """Return the set of package and module root names defined by the target."""
    roots: set[str] = set()
    target_resolved = target.resolve()
    if target.is_file():
        roots.add(target.stem)
        return roots

    roots.add(target.name)
    roots.add(target_resolved.name)
    for fpath in target_files:
        rel_text: str = os.path.relpath(str(Path(fpath).resolve()), str(target_resolved))
        if rel_text == os.curdir or rel_text == os.pardir or rel_text.startswith(os.pardir + os.sep):
            continue
        parts: list[str] = rel_text.split(os.sep)
        if parts:
            first: str = parts[0]
            if first.endswith(".py"):
                roots.add(first[:-3])
            else:
                roots.add(first)
            if len(parts) > 1 and parts[0] == "src":
                sub: str = parts[1]
                if sub.endswith(".py"):
                    roots.add(sub[:-3])
                else:
                    roots.add(sub)
    return roots


def _discover_entry_points(target: Path) -> list[Path]:
    """Find runnable entry points in a target."""
    if target.is_file():
        return [target.resolve()]
    candidates: list[Path] = []
    candidate_names: list[str] = []
    main_py = target / "__main__.py"
    if main_py.is_file():
        candidates.append(main_py.resolve())
        candidate_names.append(str(main_py.resolve()))
    app_main = target / "main.py"
    if app_main.is_file():
        app_resolved = app_main.resolve()
        if str(app_resolved) not in candidate_names:
            candidates.append(app_resolved)
            candidate_names.append(str(app_resolved))
    for py_str in sorted([str(p) for p in target.glob("*.py")]):
        py_file = Path(py_str)
        resolved = py_file.resolve()
        resolved_name = str(resolved)
        if resolved_name not in candidate_names:
            try:
                text = py_file.read_text(encoding="utf-8")
                if thas(text, '__name__ == "__main__"') or thas(text, "__name__ == '__main__'"):
                    candidates.append(resolved)
                    candidate_names.append(resolved_name)
            except OSError:
                pass
    return candidates


def _oracle_command_for(
    oracle: verify.Oracle,
    target: Path,
    entry: Path,
    argv: list[str],
    call: str | None,
    call_args: list[Any],
    scratch: Path,
) -> tuple[list[str], Path]:
    """Build the CPython oracle command and the cwd to run in."""
    if call is not None:
        return verify.oracle_command(oracle, entry, argv, call, call_args, scratch), entry.parent
    if target.is_dir():
        if (target / "__main__.py").exists():
            return [oracle.executable, str(target), *argv], target.parent
        if (target / "main.py").exists():
            return [oracle.executable, "-m", f"{target.name}.main", *argv], target.parent
    return verify.oracle_command(oracle, entry, argv, call, call_args, scratch), entry.parent


def _run_bench(
    entry_point: Path,
    oracle: verify.Oracle,
    binary: Path,
    argv: list[str],
    stdin: bytes,
    timeout: float = 60.0,
    samples: int = 5,
    cpython_cmd: list[str] | None = None,
    cwd: Path | None = None,
) -> dict[str, Any]:
    """Time CPython against the native binary on the user's inputs."""
    if cpython_cmd is None:
        cpython_cmd = [oracle.executable, str(entry_point), *argv]
    native_cmd = [str(binary.absolute()), *argv]
    run_cwd = cwd or entry_point.parent

    cpython_times: list[float] = []
    native_times: list[float] = []

    # Interleaved measurement
    for _ in range(samples):
        # Time CPython
        t0 = time.perf_counter()
        c_obs = verify.run_process(cpython_cmd, stdin=stdin, cwd=run_cwd, timeout=timeout)
        t1 = time.perf_counter()
        if c_obs.timed_out:
            return {"entry": str(entry_point), "error": "CPython timed out during benchmark"}
        cpython_times.append(t1 - t0)

        # Time native binary
        t0 = time.perf_counter()
        n_obs = verify.run_process(native_cmd, stdin=stdin, cwd=run_cwd, timeout=timeout)
        t1 = time.perf_counter()
        if n_obs.timed_out:
            return {"entry": str(entry_point), "error": "native binary timed out during benchmark"}
        native_times.append(t1 - t0)

    cpython_sorted = sorted(cpython_times)
    native_sorted = sorted(native_times)
    mid = samples // 2
    c_med = cpython_sorted[mid] if samples % 2 else (cpython_sorted[mid - 1] + cpython_sorted[mid]) / 2
    n_med = native_sorted[mid] if samples % 2 else (native_sorted[mid - 1] + native_sorted[mid]) / 2

    ratio = c_med / max(n_med, 1e-9)
    return {
        "entry": str(entry_point),
        "samples": samples,
        "cpythonMs": round(c_med * 1000, 2),
        "nativeMs": round(n_med * 1000, 2),
        "ratio": round(ratio, 2),
        "speedup": f"{ratio:.1f}x CPython",
    }


def _typing_section(target: Path, target_files: list[str]) -> dict[str, Any]:
    """The typing section of the assessment (issue #1315).

    The section names the project mode, the level every file ended up at
    and the typing findings those levels surface. It is a quality report:
    it never changes what compiles, what lowers or the exit code.
    """

    from pyscriptc import typinglevels
    from pyscriptc.config import load_config

    try:
        policy = load_config(target).typing_policy()
    except Exception:
        policy = typinglevels.TypingPolicy()
    files: list[Path] = []
    for f in target_files:
        files.append(Path(f))
    findings = typinglevels.scan_files(files)
    return typinglevels.typing_report(policy, files, findings)


def _extern_manifests(target: Path, paths: list[str]) -> list[FfiManifest]:
    """The extern manifests a compile of the target loads, refusals included.

    The `--ffi` paths come first, then the `ffi` key of the target's config.
    The loader is the compile's own, so a bad manifest fails the assessment
    with the same PS4xxx code. A config that does not load declares no
    manifests here: the coverage pass reports that failure.
    """

    from pyscriptc import cli
    from pyscriptc.config import Config, load_config

    try:
        config = load_config(target)
    except Exception:
        config = Config()
    cli._load_compiler()
    return cli._load_ffi(argparse.Namespace(ffi=paths), config)


def assess(
    target: Path,
    *,
    bench: bool = False,
    verify_diff: bool = False,
    run_argv: list[str] | None = None,
    stdin_path: str | None = None,
    call: str | None = None,
    call_args: list[Any] | None = None,
    timeout: float = verify.DEFAULT_TIMEOUT,
    compile_args: Any = None,
    exclude: frozenset[Path] | None = None,
) -> dict[str, Any]:
    """Run full assessment on target.

    `compile_args.ffi` names extern manifests; they and the config's own
    apply to every analysis pass, as they do to a compile of the target.
    """
    target = Path(target)
    if not target.exists():
        raise IRError(f"source not found: {target}")
    target_resolved = target.resolve()

    argv = list(run_argv or [])
    stdin = Path(stdin_path).read_bytes() if stdin_path and Path(stdin_path).exists() else b""
    manifests = _extern_manifests(target, list(getattr(compile_args, "ffi", None) or []))

    # 1. Run coverage
    try:
        cov_report = coverage.build_report(target, ffi=manifests, exclude=exclude)
    except Exception as exc:
        cov_report = {
            "schemaVersion": 2,
            "target": str(target),
            "summary": {
                "files": 0,
                "definitions": 0,
                "nativeDefinitions": 0,
                "fences": 0,
                "rootFences": 0,
            },
            "fences": [],
            "definitions": [],
            "capabilities": {
                "byFile": [],
                "totals": {"files": 0, "definitions": 0, "native": 0, "fenced": 0, "island": 0},
            },
            "error": str(exc),
        }

    # 2. Run imports
    try:
        imp_report = imports.build_report(target, ffi=manifests)
    except Exception as exc:
        imp_report = {
            "schemaVersion": 2,
            "target": str(target),
            "summary": {"imports": 0, "statements": 0, "byLane": {}, "byLadder": {}, "byCapability": {}},
            "imports": [],
            "error": str(exc),
        }

    # 3. Gather files
    capabilities_by_file = {
        str(Path(tacc(item, "file")).resolve()): item
        for item in tget(tget(cov_report, "capabilities", {}), "byFile", [])
    }
    if target.is_file():
        target_files = [str(target.resolve())]
    else:
        discovered_set = {str(Path(p).resolve()) for p in capabilities_by_file.keys()}
        for py_path in target.rglob("*.py"):
            resolved_py = py_path.resolve()
            if exclude and any(parent in exclude or resolved_py in exclude for parent in resolved_py.parents):
                continue
            discovered_set.add(str(resolved_py))
        target_files = sorted(discovered_set)

    fences_by_file: dict[str, list[dict[str, Any]]] = {}
    for fence in tget(cov_report, "fences", []):
        fpath = str(Path(tacc(fence, "file")).resolve())
        fences_by_file.setdefault(fpath, []).append(fence)

    # Files the tree could not analyse at all (issue #730): each is a
    # refused file carrying the reason, not a silent zero.
    failed_by_file = {
        str(Path(tacc(item, "file")).resolve()): str(tacc(item, "reason"))
        for item in tget(cov_report, "failedFiles", [])
    }
    # Files the tree walk skips by design (issue #764): a dunder `__main__`
    # or a name CPython cannot import. They are not refused; the report
    # names them skipped, the way the compile path notes them.
    skipped_by_file = {
        str(Path(tacc(item, "file")).resolve()): str(tget(item, "reason", ""))
        for item in tget(cov_report, "skippedFiles", [])
    }

    from pyscriptc import boxed

    file_results: list[dict[str, Any]] = []
    untyped_imports_needed: dict[str, dict[str, Any]] = {}
    stays_blocked: list[dict[str, Any]] = []
    demotion_plans: list[dict[str, Any]] = []
    package_roots = _target_package_roots(target, target_files)

    for fpath in target_files:
        fpath_resolved = str(Path(fpath).resolve())
        cap = capabilities_by_file.get(fpath_resolved, {})
        local_fences = fences_by_file.get(fpath_resolved, [])

        total_defs = tget(cap, "definitions", 0)
        native_defs = tget(cap, "native", 0)
        fenced_defs = tget(cap, "fenced", 0)
        island_defs = tget(cap, "island", 0)
        fence_count = len(local_fences)

        skipped_reason = skipped_by_file.get(fpath_resolved)
        if not cap and fence_count == 0 and skipped_reason is None:
            try:
                tree = ast.parse(Path(fpath_resolved).read_text(encoding="utf-8"), filename=fpath_resolved)
                defs = coverage._definitions(tree)
                total_defs = len(defs)
                native_defs = total_defs
            except Exception:
                pass

        has_error = bool(tget(cov_report, "error"))
        failed_reason = failed_by_file.get(fpath_resolved)
        if skipped_reason is not None:
            status = STATUS_SKIPPED
        elif has_error or failed_reason is not None:
            status = STATUS_REFUSED
            local_fences = [
                {
                    "code": "PS3001",
                    "message": failed_reason if failed_reason is not None else tacc(cov_report, "error"),
                    "family": "construct-other",
                    "line": 1,
                    "col": 1,
                    "statement": "",
                }
            ]
            fence_count = 1
        elif fence_count == 0:
            status = STATUS_FULLY
        elif native_defs > 0:
            status = STATUS_PARTLY
        else:
            status = STATUS_REFUSED

        # Relativize fpath for clean display
        if target.is_file():
            rel_path = target.name
        else:
            try:
                rel_path = os.path.relpath(fpath_resolved, target_resolved)
            except ValueError:
                rel_path = fpath

        grouped: dict[str, list[dict[str, Any]]] = {
            ROOT_REFLECTION: [],
            ROOT_UNTYPED_IMPORT: [],
            ROOT_UNSUPPORTED: [],
        }

        for fence in local_fences:
            is_not_exported = thas(tget(fence, "message", ""), "is not exported")
            is_partial_stdlib = is_stdlib_partial(fence)
            root_cause = ROOT_UNSUPPORTED if is_partial_stdlib else root_cause_of(fence)
            idiom = nearest_typed_idiom(fence)
            culprit = mechanism_of(tget(fence, "message", "")) if root_cause == ROOT_REFLECTION else None
            import_name = _extract_import_name(fence) if root_cause == ROOT_UNTYPED_IMPORT else ""

            # Filter out imports whose root is in the assessed package itself or in stdlib

            is_own_pkg = bool(import_name and import_name.split(".")[0] in package_roots)
            is_stdlib = bool(
                import_name
                and (
                    import_name.split(".")[0] in sys.stdlib_module_names
                    or import_name.split(".")[0] in stdlib_queue.QUEUE
                )
            )
            if is_own_pkg or is_not_exported or is_partial_stdlib or is_stdlib:
                route_import_name = ""
            else:
                route_import_name = import_name

            item = {
                "code": tget(fence, "code", ""),
                "message": tget(fence, "message", ""),
                "line": tget(fence, "line", 1),
                "col": tget(fence, "col", 1),
                "definition": tget(fence, "definition"),
                "statement": tget(fence, "statement", ""),
                "rootCause": root_cause,
                "culprit": culprit,
                "typedIdiom": idiom,
                "importName": route_import_name,
                "nameMissing": is_not_exported,
                "stdlibPartial": is_partial_stdlib,
            }
            grouped[root_cause].append(item)

            if root_cause == ROOT_UNTYPED_IMPORT and route_import_name:
                if route_import_name not in untyped_imports_needed:
                    tset(
                        untyped_imports_needed,
                        route_import_name,
                        {
                            "name": route_import_name,
                            "policyLine": f'{route_import_name} = "island"',
                            "construct": tget(fence, "statement") or f"import {route_import_name}",
                            "file": rel_path,
                            "line": tget(fence, "line", 1),
                        },
                    )
            elif root_cause == ROOT_UNSUPPORTED:
                reason = (
                    "partially lowered stdlib module keeps fence with named idiom"
                    if is_partial_stdlib
                    else "unsupported construct outside island routing"
                )
                if tget(fence, "message", "") == boxed.BASE_REFUSAL_MESSAGE:
                    # Issue #1312: a class-base refusal is not a construct
                    # the island cannot route: the class demotes as one
                    # unit, and the demotion plan below names the base.
                    reason = "class base demotes to the island per class (see the demotion plans)"
                stays_blocked.append(
                    {
                        "file": rel_path,
                        "line": tget(fence, "line", 1),
                        "code": tget(fence, "code", ""),
                        "family": tget(fence, "family", ""),
                        "message": tget(fence, "message", ""),
                        "hint": idiom,
                        "reason": reason,
                    }
                )

        local_defs: list[dict[str, Any]] = []
        tree: ast.Module | None = None
        try:
            tree = ast.parse(Path(fpath_resolved).read_text(encoding="utf-8"), filename=fpath_resolved)
            for d in coverage._definitions(tree):
                local_defs.append({"name": d.name})
        except Exception:
            pass

        from pyscriptc import boxed

        # Issue #1307: the definitions the source marks `@island` plan
        # island on purpose; the map names the deliberate routing like any
        # other demotion cause.
        file_plane_map = boxed.plane_map(
            local_fences,
            local_defs,
            entry=None,
            tree=tree,
            island_marked=boxed.island_marked_definitions(tree) if tree is not None else None,
        )
        # The file counts follow the plane map for the marked definitions
        # only (issue #1307): an `@island`-marked definition plans island,
        # so it is not native. The other definitions keep the coverage
        # classifier's counts, as before.
        marked_here = tget(file_plane_map, "islandMarked", [])
        if marked_here:
            file_planes = {**_str_map(file_plane_map, "functions"), **_str_map(file_plane_map, "classes")}
            marked_island = sum(1 for name in marked_here if file_planes.get(name) == boxed.ISLAND)
            island_defs += marked_island
            native_defs = max(native_defs - marked_island, 0)
        # Issue #1312: the per-class demotion plan the class-base refusals
        # imply. The plan is analysis only: the fences stay fences, the plan
        # names what the boxed-class ABI (N1 step 2) will route.
        demotion_plans.extend(boxed.class_base_demotions(tree, local_fences, rel_path))

        file_results.append(
            {
                "file": rel_path,
                "absolutePath": fpath,
                "status": status,
                "skipReason": skipped_reason or "",
                "definitions": total_defs,
                "native": native_defs,
                "fenced": fenced_defs,
                "island": island_defs,
                "fences": fence_count,
                "groupedFences": grouped,
                "planeMap": file_plane_map,
            }
        )

    # 4. Summary calculation
    cap_totals = tget(tget(cov_report, "capabilities", {}), "totals", {})
    tot_defs = max(tget(cap_totals, "definitions", 0), sum(tacc(f, "definitions") for f in file_results))
    # The summary counts and the per-file plane maps must agree (issue #814):
    # the plane map is what the fallback tier actually plans (a fenced
    # definition rides the island, and the call cascade demotes its native
    # callers), so the summary reads the same maps instead of the coverage
    # classifier, which only knows the reflection route. `blocked` is the
    # residual: definitions with fences the maps never counted (parse
    # failures, dunder-named definitions the planner skips), not a
    # self-compilation forecast: with `--fallback=cpython` a fenced
    # definition rides the island and still runs.
    isl_defs = 0
    nat_defs = 0
    for f in file_results:
        f_plane = tget(f, "planeMap", {})
        for plane in {**_str_map(f_plane, "functions"), **_str_map(f_plane, "classes")}.values():
            if plane == boxed.ISLAND:
                isl_defs += 1
            elif plane == boxed.NATIVE:
                nat_defs += 1
    blk_defs = max(tot_defs - isl_defs - nat_defs, 0)

    files_fully = sum(1 for f in file_results if tacc(f, "status") == STATUS_FULLY)
    files_partly = sum(1 for f in file_results if tacc(f, "status") == STATUS_PARTLY)
    files_refused = sum(1 for f in file_results if tacc(f, "status") == STATUS_REFUSED)
    files_skipped = sum(1 for f in file_results if tacc(f, "status") == STATUS_SKIPPED)

    if tot_defs > 0:
        share_nat = round(nat_defs / tot_defs, 4)
        share_isl = round(isl_defs / tot_defs, 4)
        share_blk = round(blk_defs / tot_defs, 4)
    else:
        # Fall back to file counts when there are no class/function definitions
        if file_results:
            if files_fully == len(file_results):
                share_nat, share_isl, share_blk = 1.0, 0.0, 0.0
            else:
                has_island = any(tacc(tacc(f, "groupedFences"), ROOT_REFLECTION) for f in file_results)
                if has_island:
                    share_nat, share_isl, share_blk = 0.0, 1.0, 0.0
                else:
                    share_nat, share_isl, share_blk = 0.0, 0.0, 1.0
        else:
            share_nat, share_isl, share_blk = 0.0, 0.0, 0.0

    # 5. Imports classification
    # N2 (issue #1308): closed-table refusals that are library facts are
    # notes, not fences. The coverage pass lowers under the default island
    # routing, so the fence list no longer carries them; what remains here
    # is the note list the lowerer recorded.
    island_notes: list[dict[str, Any]] = list(tget(cov_report, "notes", []))

    assessed_imports = []
    for item in tget(imp_report, "imports", []):
        imp_name = tacc(item, "name")
        imp_root = imp_name.split(".")[0]
        is_own = imp_root in package_roots

        cap = tget(item, "capability", {})
        routing = tget(cap, "routing", "native")
        codes = tget(cap, "codes", [])

        if not is_own and (routing == "island" or imp_name in untyped_imports_needed):
            effective_routing = "island"
            ladder_text = "island (requires libpython)"
            requires_libpython = True
        elif routing == "fenced" and codes:
            effective_routing = "fenced"
            ladder_text = f"native: fences ({', '.join(codes)})"
            requires_libpython = tget(item, "requiresLibpython", False)
        else:
            effective_routing = "native"
            ladder_text = "native"
            requires_libpython = False

        assessed_imports.append(
            {
                "name": imp_name,
                "ladder": ladder_text,
                "routing": effective_routing,
                "codes": codes,
                "requiresLibpython": requires_libpython,
                "distribution": tget(item, "distribution", ""),
            }
        )
        # A manifest-bound import has no island route to recommend, whatever
        # fences its uses carry.
        extern_bound = tget(item, "source", "") == imports.SOURCE_MANIFEST
        if not is_own and not extern_bound and routing != "native" and imp_name not in untyped_imports_needed:
            if imp_name not in sys.stdlib_module_names and imp_name not in stdlib_queue.QUEUE:
                tset(
                    untyped_imports_needed,
                    imp_name,
                    {
                        "name": imp_name,
                        "policyLine": f'{imp_name} = "island"',
                        "construct": f"import {imp_name}",
                        "file": tget(tget(item, "sites", [{}])[0], "file", ""),
                        "line": tget(tget(item, "sites", [{}])[0], "line", 1),
                    },
                )

    # 6. Island Routing and per-definition plane map
    all_fences = tget(cov_report, "fences", [])
    all_defs: list[dict[str, Any]] = []
    for f in file_results:
        f_plane = tget(f, "planeMap", {})
        for name in _str_map(f_plane, "functions"):
            all_defs.append({"name": name})
    unique_all_defs = [{"name": n} for n in dict.fromkeys(tacc(d, "name") for d in all_defs)]
    merged_demoted_by: dict[str, str] = {}
    merged_marked: set[str] = set()
    for f in file_results:
        f_plane = tget(f, "planeMap", {})
        merged_demoted_by.update(tget(f_plane, "demotedBy", {}))
        merged_marked.update(tget(f_plane, "islandMarked", []))
    overall_plane_map = boxed.plane_map(
        all_fences,
        unique_all_defs,
        entry=None,
        demoted_by=merged_demoted_by,
        tree=tree if target.is_file() else None,
        island_marked=merged_marked,
    )

    policy_lines: list[str] = []
    if untyped_imports_needed:
        policy_lines.append("[tool.pyscriptc.imports]")
        for route in sorted(untyped_imports_needed.values(), key=lambda r: tacc(r, "name")):
            policy_lines.append(f'{tacc(route, "name")} = "island"')

    island_fn_names = boxed.island_names(overall_plane_map)
    if island_fn_names:
        policy_lines.append("[tool.pyscriptc.fallback]")
        policy_lines.append("definitions = true")

    # N2 (issue #1308): an import outside the closed table routes to the
    # island by default, so no `[imports]` policy line is needed for it; the
    # notes name the imports that took that route.
    if island_notes:
        policy_lines = []

    island_routing = {
        "policyLines": policy_lines,
        "routes": sorted(untyped_imports_needed.values(), key=lambda r: tacc(r, "name")),
        "staysBlocked": stays_blocked,
    }

    # The per-class demotion plans (issue #1312): one entry per class whose
    # base the lowerer refuses, with the demotion the boxed-class ABI routes.
    # Deduplicated by (file, class, line): a plan is per class definition.
    seen_plans: set[tuple[str, str, int]] = set()
    unique_plans: list[dict[str, Any]] = []
    for item in demotion_plans:
        key = (tget(item, "file", ""), tget(item, "class", ""), tget(item, "line", 0))
        if key in seen_plans:
            continue
        seen_plans.add(key)
        unique_plans.append(item)

    total_imports = len(assessed_imports)
    isl_imports = sum(1 for i in assessed_imports if tacc(i, "routing") == "island")
    nat_imports = sum(1 for i in assessed_imports if tacc(i, "routing") == "native")
    fnc_imports = sum(1 for i in assessed_imports if tacc(i, "routing") == "fenced")
    share_import_island = round(isl_imports / total_imports, 4) if total_imports > 0 else 0.0

    # 7. Compilable entry points
    entry_points = _discover_entry_points(target)
    compilable_entries: list[Path] = []
    rejected_entries: list[tuple[Path, str]] = []
    for entry in entry_points:
        entry_resolved = str(entry.resolve())
        matching_file = next((f for f in file_results if tacc(f, "absolutePath") == entry_resolved), None)
        if matching_file is not None:
            if tacc(matching_file, "status") == STATUS_FULLY:
                compilable_entries.append(entry)
            else:
                reason = f"status is {tacc(matching_file, 'status')}"
                grouped = tget(matching_file, "groupedFences") or {}
                unsupported = tget(grouped, "unsupported-construct") or []
                if unsupported:
                    first = unsupported[0]
                    reason += (
                        f"; first fence line {tget(first, 'line')}: {tget(first, 'code')} {tget(first, 'message')}"
                    )
                rejected_entries.append((entry, reason))
        elif not file_results or all(tacc(f, "status") == STATUS_FULLY for f in file_results):
            compilable_entries.append(entry)
        else:
            rejected_entries.append((entry, "the entry is not part of the assessed file set"))

    oracle: verify.Oracle | None = None
    if bench or verify_diff:
        try:
            oracle = verify.find_oracle()
        except Exception:
            oracle = None

    verify_receipts: list[dict[str, Any]] = []
    bench_results: list[dict[str, Any]] = []

    if verify_diff or bench:
        for entry in compilable_entries:
            if oracle is None:
                err_msg = "no CPython 3.14 oracle available: set PYSC_ORACLE or run `uv python install 3.14`"
                if verify_diff:
                    verify_receipts.append({"entry": str(entry), "error": err_msg})
                if bench:
                    bench_results.append({"entry": str(entry), "error": err_msg})
                continue

            # Build binary for run
            key = f"assess-{entry.stem}-{entry.stat().st_mtime_ns}"
            from pyscriptc import cli

            is_dir_target = target.is_dir()
            if is_dir_target:
                compile_source = str(target.resolve())
                program_mode = True
                name = target.resolve().name or "app"
            else:
                compile_source = str(entry.resolve())
                program_mode = False
                name = entry.stem or "app"

            with tempfile.TemporaryDirectory(prefix="pyscriptc-assess-") as scratch_name:
                scratch = Path(scratch_name)
                bin_path = scratch / name

                c_args = compile_args or argparse.Namespace(
                    source=compile_source,
                    program=program_mode,
                    call=call,
                    args=repr(call_args or []),
                    driver=None,
                    target=None,
                    linker=None,
                    sanitize=None,
                    debug_info=False,
                    skip_check=True,
                    checker="pyrefly",
                    no_cache=False,
                    ffi=[],
                )
                c_args.source = compile_source
                c_args.program = program_mode
                try:
                    binary, cache_hit, code, compile_log = cli._verify_binary(c_args, name, key, scratch)
                except Exception as exc:
                    code = 1
                    compile_log = str(exc)
                    binary = bin_path

                if code != 0:
                    fail_rec = verify.failure_receipt(str(entry), oracle, code, compile_log, timeout_seconds=timeout)
                    if verify_diff:
                        verify_receipts.append(fail_rec)
                    if bench:
                        bench_results.append({"entry": str(entry), "error": f"build failed with exit {code}"})
                    continue

                cpython_cmd, run_cwd = _oracle_command_for(oracle, target, entry, argv, call, call_args, scratch)

                if verify_diff:
                    started = time.monotonic()
                    expected = verify.run_process(cpython_cmd, stdin=stdin, cwd=run_cwd, timeout=timeout)
                    native = verify.run_process(
                        [str(binary.absolute()), *argv], stdin=stdin, cwd=run_cwd, timeout=timeout
                    )
                    checks = verify.compare(expected, native)
                    call_entry = None
                    if call is not None:
                        call_entry = {
                            "function": call,
                            "args": call_args or [],
                            "match": tacc(checks[0], "match"),
                            "comparedIn": "stdout",
                        }
                    receipt = verify.Receipt(
                        source=str(entry),
                        oracle=oracle,
                        binary=str(binary),
                        binary_bytes=verify._binary_size(binary),
                        argv=list(argv),
                        stdin_path=stdin_path,
                        stdin_bytes=len(stdin),
                        checks=checks,
                        call=call_entry,
                        cache_hit=cache_hit,
                        compile_ms=0,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        timeout_seconds=timeout,
                    )
                    verify_receipts.append(receipt.as_dict())

                if bench:
                    b_res = _run_bench(
                        entry,
                        oracle,
                        binary,
                        argv,
                        stdin,
                        timeout=timeout,
                        cpython_cmd=cpython_cmd,
                        cwd=run_cwd,
                    )
                    bench_results.append(b_res)

    summary = {
        "files": {
            "total": len(file_results),
            "fully": files_fully,
            "partly": files_partly,
            "refused": files_refused,
            "skipped": files_skipped,
        },
        "definitions": {
            "total": tot_defs,
            "native": nat_defs,
            "island": isl_defs,
            "blocked": blk_defs,
        },
        "shares": {
            "native": share_nat,
            "island": share_isl,
            "blocked": share_blk,
            "importIsland": share_import_island,
        },
        "imports": {
            "total": total_imports,
            "native": nat_imports,
            "fenced": fnc_imports,
            "island": isl_imports,
            "share": share_import_island,
        },
        "requiresLibpython": any(
            tacc(i, "requiresLibpython") or tacc(i, "routing") == "island" for i in assessed_imports
        )
        or isl_defs > 0
        or bool(island_fn_names),
    }

    micro_mismatch = (oracle.version != verify.TARGET_CPYTHON) if oracle is not None else False

    typing_section = _typing_section(target, target_files)

    # Issue #1458: the offload-boundary report folds the plane maps into
    # ranked demotion causes. It reads the same assessed imports, so a
    # manifest-bound import never counts as an island boundary.
    boundary_report = boundary.build(file_results, assessed_imports)

    return {
        "schemaVersion": SCHEMA_VERSION,
        "target": str(target),
        "targetVersion": verify.TARGET_CPYTHON,
        "microMismatch": micro_mismatch,
        "summary": summary,
        "typing": typing_section,
        "boundary": boundary_report,
        "planeMap": overall_plane_map,
        "fallback": overall_plane_map,
        "islandImports": [tacc(i, "name") for i in assessed_imports if tacc(i, "routing") == "island"],
        "files": file_results,
        "imports": assessed_imports,
        "islandRouting": island_routing,
        "demotionPlans": unique_plans,
        "notes": island_notes,
        "compilableEntries": [str(e) for e in compilable_entries],
        "rejectedEntries": [[str(e), why] for e, why in rejected_entries],
        "verify": verify_receipts if verify_diff else None,
        "bench": bench_results if bench else None,
    }


def _plan_list(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The demotion plans the report carries, as a list of records.

    The plans are analysis output, so the report may carry them under any
    shape a caller hands in: only the well-formed records pass.
    """

    plans: list[dict[str, Any]] = []
    if thas(report, "demotionPlans"):
        plan_items: list[dict[str, Any]] = tacc(report, "demotionPlans")
        for item in plan_items:
            entry: dict[str, Any] = item
            plans.append(entry)
    return plans


def render_text(
    report: dict[str, Any],
    *,
    show_all: bool = False,
    top_n: int = DEFAULT_TOP_N,
) -> str:
    """Format the assessment report as human-readable text."""
    target_name: str = tacc(report, "target")
    lines: list[str] = [f"assess {target_name}:", ""]

    summary: dict[str, Any] = tacc(report, "summary")
    shares: dict[str, float] = tacc(summary, "shares")
    defs: dict[str, int] = tacc(summary, "definitions")
    files_sum: dict[str, int] = tacc(summary, "files")
    imps_sum: dict[str, int] = tacc(summary, "imports")

    lines.append("Summary:")
    defs_total: int = tacc(defs, "total")
    if defs_total > 0:
        nat_defs: int = tacc(defs, "native")
        isl_defs: int = tacc(defs, "island")
        blk_defs: int = tacc(defs, "blocked")
        native_share: float = tacc(shares, "native")
        island_share: float = tacc(shares, "island")
        blocked_share: float = tacc(shares, "blocked")
        import_share: float = tacc(shares, "importIsland")
        lines.append(f"  Native:   {native_share * 100:5.1f}% ({nat_defs} of {defs_total} definitions)")
        imps_total: int = tacc(imps_sum, "total")
        import_note = f", {import_share * 100:5.1f}% import-level" if imps_total > 0 else ""
        lines.append(f"  Island:   {island_share * 100:5.1f}% ({isl_defs} of {defs_total} definitions{import_note})")
        lines.append(f"  Blocked:  {blocked_share * 100:5.1f}% ({blk_defs} of {defs_total} definitions)")
    else:
        native_share2: float = tacc(shares, "native")
        island_share2: float = tacc(shares, "island")
        blocked_share2: float = tacc(shares, "blocked")
        import_share2: float = tacc(shares, "importIsland")
        files_total: int = tacc(files_sum, "total")
        status_word = "compiles natively" if native_share2 == 1.0 else "fenced"
        lines.append(f"  Native:   {native_share2 * 100:5.1f}% ({files_total} files, {status_word})")
        imps_total2: int = tacc(imps_sum, "total")
        import_note = f" ({import_share2 * 100:5.1f}% import-level)" if imps_total2 > 0 else ""
        lines.append(f"  Island:   {island_share2 * 100:5.1f}%{import_note}")
        lines.append(f"  Blocked:  {blocked_share2 * 100:5.1f}%")

    files_total2: int = tacc(files_sum, "total")
    files_fully: int = tacc(files_sum, "fully")
    files_partly: int = tacc(files_sum, "partly")
    files_refused: int = tacc(files_sum, "refused")
    files_skipped: int = tget(files_sum, "skipped", 0)
    skipped_note = f", {files_skipped} skipped" if files_skipped else ""
    lines.append(
        f"  Files:    {files_total2} ({files_fully} lowers fully, {files_partly} partly, "
        f"{files_refused} refused{skipped_note})"
    )
    imps_total3: int = tacc(imps_sum, "total")
    imps_native: int = tacc(imps_sum, "native")
    imps_fenced: int = tacc(imps_sum, "fenced")
    imps_island: int = tacc(imps_sum, "island")
    lines.append(f"  Imports:  {imps_total3} ({imps_native} native, {imps_fenced} fenced, {imps_island} island)")
    lines.append("")

    lines.append("Files:")
    files_list: list[dict[str, Any]] = tacc(report, "files")
    if not show_all and len(files_list) > 10:
        display_files: list[dict[str, Any]] = files_list[:10]
        files_overflow: int = len(files_list) - 10
    else:
        display_files = files_list
        files_overflow = 0

    for f in display_files:
        f_status: str = tacc(f, "status")
        f_file: str = tacc(f, "file")
        if f_status == STATUS_SKIPPED:
            skip_reason: str = tacc(f, "skipReason")
            suffix = f" ({skip_reason})" if skip_reason else ""
            lines.append(f"  {f_file}: skipped{suffix}")
            continue
        status_label: str = f"lowers {f_status}" if f_status in [STATUS_FULLY, STATUS_PARTLY] else STATUS_REFUSED
        f_native: int = tacc(f, "native")
        f_fenced: int = tacc(f, "fenced")
        f_island: int = tacc(f, "island")
        f_definitions: int = tacc(f, "definitions")
        f_fences: int = tacc(f, "fences")
        detail = (
            f"({f_native} native, {f_fenced} fenced, {f_island} island "
            f"of {f_definitions} definitions, {f_fences} fences)"
            if f_definitions > 0
            else f"({f_fences} fences)"
        )
        lines.append(f"  {f_file}: {status_label} {detail}")

        grouped: dict[str, list[dict[str, Any]]] = tacc(f, "groupedFences")
        for root_cause, label in (
            (ROOT_REFLECTION, "reflection"),
            (ROOT_UNTYPED_IMPORT, "untyped import"),
            (ROOT_UNSUPPORTED, "unsupported construct"),
        ):
            items: list[dict[str, Any]] = grouped[root_cause]
            if not items:
                continue
            lines.append(f"    {label}:")
            if not show_all and len(items) > top_n:
                to_show: list[dict[str, Any]] = items[:top_n]
                overflow: int = len(items) - top_n
            else:
                to_show = items
                overflow = 0

            for item in to_show:
                item_line: int = tacc(item, "line")
                if root_cause == ROOT_REFLECTION:
                    culprit: str = tacc(item, "culprit")
                    culprit_str = f"{culprit}: " if culprit else ""
                    item_message: str = tacc(item, "message")
                    lines.append(f"      - line {item_line}: {culprit_str}{item_message}")
                    typed_idiom: str = tacc(item, "typedIdiom")
                    if typed_idiom:
                        lines.append(f"        typed idiom: {typed_idiom}")
                elif root_cause == ROOT_UNTYPED_IMPORT:
                    item_message2: str = tacc(item, "message")
                    lines.append(f"      - line {item_line}: {item_message2}")
                    import_name: str = tget(item, "importName", "")
                    name_missing: bool = tget(item, "nameMissing", False)
                    message_text: str = tget(item, "message", "")
                    if name_missing or thas(message_text, "is not exported"):
                        lines.append("        name is missing")
                    elif import_name:
                        lines.append(f'        island route: {import_name} = "island"')
                else:  # ROOT_UNSUPPORTED
                    item_code: str = tacc(item, "code")
                    item_message3: str = tacc(item, "message")
                    lines.append(f"      - line {item_line}: {item_code} {item_message3}")
                    typed_idiom2: str = tacc(item, "typedIdiom")
                    if typed_idiom2:
                        lines.append(f"        typed idiom: {typed_idiom2}")
                    if tget(item, "stdlibPartial", False):
                        lines.append(
                            "        partially lowered stdlib module keeps fence with named idiom (no island route)"
                        )

            if overflow > 0:
                lines.append(f"        ... and {overflow} more {label} fence(s) (use --all for full list)")

    if files_overflow > 0:
        lines.append(f"  ... and {files_overflow} more file(s) (use --all for full list)")

    lines.append("")

    typing_section: dict[str, Any] | None = tget(report, "typing")
    if typing_section is not None:
        _render_assess_typing(lines, typing_section)

    plane_map: dict[str, Any] = tacc(report, "planeMap")
    functions_map: dict[str, str] = _str_map(plane_map, "functions")
    module_top_level_raw: str = tget(plane_map, "moduleTopLevel", "")
    if len(plane_map) > 0 and (functions_map or module_top_level_raw):
        lines.append("Plane map:")
        module_top: str = tget(plane_map, "moduleTopLevel", "native")
        lines.append(f"  module top level: {module_top}")
        demoted_by: dict[str, str] = tget(plane_map, "demotedBy", {})
        for fn_name in sorted([name for name in functions_map]):
            plane: str = functions_map[fn_name]
            demoted_reason: str = demoted_by.get(fn_name, "")
            if demoted_reason:
                lines.append(f"  {fn_name}: {plane} (demoted by {demoted_reason})")
            else:
                lines.append(f"  {fn_name}: {plane}")
        lines.append("")

    boundary_section: dict[str, Any] | None = tget(report, "boundary")
    if boundary_section is not None:
        _render_boundary(lines, boundary_section, show_all=show_all, top_n=top_n)

    imps_list: list[dict[str, Any]] = tacc(report, "imports")
    if imps_list:
        lines.append("Imports:")
        if not show_all and len(imps_list) > 10:
            display_imps: list[dict[str, Any]] = imps_list[:10]
            imps_overflow: int = len(imps_list) - 10
        else:
            display_imps = imps_list
            imps_overflow = 0

        for imp in display_imps:
            imp_name: str = tacc(imp, "name")
            imp_ladder: str = tacc(imp, "ladder")
            lines.append(f"  {imp_name}: {imp_ladder}")
        if imps_overflow > 0:
            lines.append(f"  ... and {imps_overflow} more import(s) (use --all for full list)")
        lines.append("")

    island_routing: dict[str, Any] = tacc(report, "islandRouting")
    lines.append("Path to the island:")
    policy_lines: list[str] = tacc(island_routing, "policyLines")
    if policy_lines:
        lines.append("  Add to pyproject.toml:")
        for policy_line in policy_lines:
            lines.append(f"    {policy_line}")
        routes: list[dict[str, Any]] = tacc(island_routing, "routes")
        if routes:
            for route in routes:
                route_construct: str = tacc(route, "construct")
                route_file: str = tacc(route, "file")
                route_line: int = tacc(route, "line")
                lines.append(f"    # forced by: {route_construct} ({route_file}:{route_line})")
    else:
        lines.append("  (no island routes needed)")

    notes: list[dict[str, Any]] = tget(report, "notes", [])
    if notes:
        lines.append("")
        lines.append("  Imports routed to the island by default:")
        for note in notes:
            lines.append(f"    {tacc(note, 'name')}: not in the closed import table (island lane)")

    lines.append("")
    lines.append("  Stays blocked (cannot route to island):")
    stays_blocked: list[dict[str, Any]] = tacc(island_routing, "staysBlocked")
    if stays_blocked:
        blocked_list: list[dict[str, Any]] = stays_blocked
        if not show_all and len(blocked_list) > top_n:
            display_blocked: list[dict[str, Any]] = blocked_list[:top_n]
            blocked_overflow: int = len(blocked_list) - top_n
        else:
            display_blocked = blocked_list
            blocked_overflow = 0

        for blk in display_blocked:
            blk_hint: str = tacc(blk, "hint")
            hint_str = f" - {blk_hint}" if blk_hint else ""
            blk_reason: str = tget(blk, "reason", "")
            reason_str = (
                f" ({blk_reason})"
                if blk_reason and blk_reason != "unsupported construct outside island routing"
                else ""
            )
            blk_file: str = tacc(blk, "file")
            blk_line: int = tacc(blk, "line")
            blk_code: str = tacc(blk, "code")
            blk_family: str = tacc(blk, "family")
            lines.append(f"    {blk_file}:{blk_line}: {blk_code} {blk_family}{hint_str}{reason_str}")

        if blocked_overflow > 0:
            lines.append(f"    ... and {blocked_overflow} more blocked construct(s) (use --all for full list)")
    else:
        lines.append("    (none)")

    # The per-class demotion plans (issue #1312): each entry names the class
    # whose base the lowerer refuses and the demotion the boxed-class ABI
    # routes. Plans are analysis, not policy lines: the fences stay fences.
    demotion_plans: list[dict[str, Any]] = _plan_list(report)
    if demotion_plans:
        lines.append("")
        lines.append("Class demotion plans (base refusals route per class to the island):")
        plan_list: list[dict[str, Any]] = demotion_plans
        plan_overflow = 0
        if not show_all and len(plan_list) > top_n:
            plan_list = plan_list[:top_n]
            plan_overflow = len(demotion_plans) - top_n
        for plan_item in plan_list:
            plan_cls: str = tget(plan_item, "class", "")
            plan_kind: str = tget(plan_item, "baseKind", "")
            plan_kind_str = f" ({plan_kind})" if plan_kind else ""
            plan_text: str = tget(plan_item, "plan", "")
            plan_file: str = tget(plan_item, "file", "")
            plan_where: str = f"{plan_file}:" if plan_file else ""
            plan_line: int = tget(plan_item, "line", 0)
            lines.append(f"  {plan_where}{plan_line}: {plan_cls}{plan_kind_str}: {plan_text}")
        if plan_overflow > 0:
            lines.append(f"  ... and {plan_overflow} more class demotion plan(s) (use --all for full list)")

    verify_list: list[dict[str, Any]] | None = tacc(report, "verify")
    if verify_list is not None:
        lines.append("")
        lines.append("Verify:")
        if not verify_list:
            lines.append("  (no compilable entry point to verify)")
        for rec in verify_list:
            if thas(rec, "error"):
                rec_error_obj: dict[str, str] = tget(rec, "error", {})
                has_output: bool = thas(rec_error_obj, "output")
            else:
                has_output = True
            if thas(rec, "error") and not has_output:
                rec_entry: str = tget(rec, "entry", target_name)
                rec_error: str = tacc(rec, "error")
                lines.append(f"  {rec_entry}: {rec_error}")
            elif thas(rec, "checks"):
                from pyscriptc.verify import Oracle, Receipt

                rec_source: str = tacc(rec, "source")
                oracle_info: dict[str, Any] = tacc(rec, "oracle")
                oracle_exe: str = tacc(oracle_info, "executable")
                oracle_ver: str = tacc(oracle_info, "version")
                oracle_minor: str = tget(oracle_info, "minor", "")
                oracle_subset: bool = bool(tget(oracle_info, "subsetOnly", False))
                native_info: dict[str, Any] = tacc(rec, "native")
                native_bin: str = tacc(native_info, "binary")
                native_bytes: int = tacc(native_info, "bytes")
                rec_argv: list[str] = tacc(rec, "argv")
                stdin_info: dict[str, Any] = tacc(rec, "stdin")
                stdin_path_v: str = tacc(stdin_info, "path")
                stdin_bytes_v: int = tacc(stdin_info, "bytes")
                rec_checks: list[dict[str, Any]] = tacc(rec, "checks")
                compile_info: dict[str, Any] = tacc(rec, "compile")
                compile_hit: bool = tacc(compile_info, "cacheHit")
                compile_ms: float = tacc(compile_info, "milliseconds")
                rec_duration: float = tacc(rec, "durationMs")
                rec_timeout: float = tacc(rec, "timeoutSeconds")
                receipt_obj = Receipt(
                    source=rec_source,
                    oracle=Oracle(oracle_exe, oracle_ver, oracle_minor, oracle_subset),
                    binary=native_bin,
                    binary_bytes=native_bytes,
                    argv=rec_argv,
                    stdin_path=stdin_path_v,
                    stdin_bytes=stdin_bytes_v,
                    checks=rec_checks,
                    call=tget(rec, "call"),
                    cache_hit=compile_hit,
                    compile_ms=compile_ms,
                    duration_ms=rec_duration,
                    timeout_seconds=rec_timeout,
                )
                rendered = verify.render_text(receipt_obj)
                for line in rendered.splitlines():
                    lines.append(f"  {line}")
            elif thas(rec, "error"):
                rendered = verify.render_failure(rec)
                for line in rendered.splitlines():
                    lines.append(f"  {line}")

    bench_list: list[dict[str, Any]] | None = tacc(report, "bench")
    if bench_list is not None:
        lines.append("")
        lines.append("Benchmark:")
        if not bench_list:
            lines.append("  (no compilable entry point to benchmark)")
            for entry, why in tget(report, "rejectedEntries", []):
                lines.append(f"    {entry}: {why}")
            if not tget(report, "rejectedEntries"):
                lines.append("    no entry point discovered: the bench looks for a top-level main.py,")
                lines.append('    __main__.py or a script with an `if __name__ == "__main__"` guard')
        for b in bench_list:
            b_entry: str = tacc(b, "entry")
            if thas(b, "error"):
                b_error: str = tacc(b, "error")
                lines.append(f"  {b_entry}: skipped ({b_error})")
            else:
                b_speedup: str = tacc(b, "speedup")
                b_native_ms: float = tacc(b, "nativeMs")
                b_cpython_ms: float = tacc(b, "cpythonMs")
                b_samples: int = tacc(b, "samples")
                lines.append(
                    f"  {b_entry}: {b_speedup} "
                    f"(median native {b_native_ms}ms vs cpython {b_cpython_ms}ms, {b_samples} samples)"
                )

    return "\n".join(lines)


_BOUNDARY_KIND = "kind"


def _render_boundary(
    lines: list[str],
    boundary_section: dict[str, Any],
    *,
    show_all: bool,
    top_n: int,
) -> None:
    """The offload-boundary section of the assess text report (issue #1458).

    One line per ranked demotion cause, with the kind telling forced island
    boundaries from accidental demotions, and the suggestion naming the
    candidate extraction unit a typed boundary would free.
    """

    summary: dict[str, Any] = tget(boundary_section, "summary", {})
    island_defs: int = tget(summary, "islandDefinitions", 0)
    if island_defs == 0:
        return
    lines.append("Offload boundaries:")
    lines.append(
        f"  {island_defs} island definitions "
        f"({tget(summary, 'forcedIsland', 0)} forced, {tget(summary, 'accidental', 0)} accidental, "
        f"{tget(summary, 'deliberate', 0)} deliberate)"
    )
    causes: list[dict[str, Any]] = tget(boundary_section, "topCauses", [])
    overflow = 0
    shown = causes
    if not show_all and len(causes) > top_n:
        shown = causes[:top_n]
        overflow = len(causes) - top_n
    for entry in shown:
        kind: str = entry[_BOUNDARY_KIND]
        root: dict[str, Any] = tget(entry, "root", {})
        root_file: str = tget(root, "file", "")
        root_line: int = int(tget(root, "line", 0))
        where = f"{root_file}:{root_line}" if root_line else root_file
        lines.append(
            f"  - {tacc(entry, 'cause')} [{kind}]: "
            f"{tacc(entry, 'affectedDefinitions')} definition(s) in {tacc(entry, 'affectedModules')}"
            f" module(s) ({where})"
        )
        suggestion: str = tget(entry, "suggestion", "")
        if suggestion:
            lines.append(f"      {suggestion}")
    if overflow > 0:
        lines.append(f"  ... and {overflow} more cause(s) (use --all for full list)")
    lines.append("")


def _render_assess_typing(lines: list[str], typing_section: dict[str, Any]) -> None:
    """The typing section of the assess text report (issue #1315).

    The section is a quality report: it names the mode, then every finding
    the level surfaces, with the severity the level gave it.
    """

    summary: dict[str, Any] = tacc(typing_section, "summary")
    shown: int = tacc(summary, "errors") + tacc(summary, "warnings")
    lines.append(f"Typing (mode {tacc(typing_section, 'mode')}): {shown} finding(s)")
    findings: list[dict[str, Any]] = tacc(typing_section, "findings")
    if not findings:
        lines.append("  (no typing findings)")
    for finding in findings:
        severity: str = tacc(finding, "severity")
        lines.append(
            f"  {severity}: {tacc(finding, 'file')}:{tacc(finding, 'line')}:"
            f" {tacc(finding, 'code')} {tacc(finding, 'message')}"
        )
    lines.append("")
