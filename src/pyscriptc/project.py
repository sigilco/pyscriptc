"""Project mode: one binary per `[project.scripts]` entry point.

`pyscriptc build` reads the pyproject's console scripts, resolves each
`module:attr` against the project's module roots (`src` by default), and
lowers the tree behind that entry into one standalone binary per script.
Two scripts of the same package compile independently; the shared modules
are lowered into each binary.

The entry contract is the console script's, not the module's: CPython runs
`module:attr` and exits with the attribute's return value, so the wrapper
the compiler synthesizes is

    def main() -> int:
        return attr()

A tree whose entry does not import a module with live script statements
lowers without the wrapper; the `importlib` machinery the real console
script uses has no lowered counterpart and is never emitted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc import config
from pyscriptc._irnode import IrNode, Span, T
from pyscriptc.emit._ir import _items, _kind, _none_type, _opt_str, _return_type
from pyscriptc.errors import IRError
from pyscriptc.package import lower_directory
from pyscriptc.tacc import tset
from pyscriptc.tirserde import dict_to_span


class ProjectError(IRError):
    """A project-mode error: the pyproject, its scripts or a root is unusable."""


def discover_pyproject(directory: Path) -> Path:
    """The project root's pyproject.toml, walking up like config discovery."""

    start = directory.resolve()
    if start.is_file():
        start = start.parent
    candidates: list[Path] = [start]
    candidates.extend(start.parents)
    for candidate in candidates:
        path = candidate / "pyproject.toml"
        if path.is_file():
            return path
    raise ProjectError(f"no pyproject.toml above {directory}")


def script_entry(pyproject: Path, name: str) -> str:
    """The `module:attr` target of one console script."""

    target = config.entry_points(pyproject).get(name)
    if target is None:
        known: str = ", ".join(sorted(config.entry_points(pyproject).keys()))
        raise ProjectError(f"{pyproject}: no console script {name!r}" + (f" (known: {known})" if known else ""))
    return target


def roots_note(pyproject: Path) -> str:
    return ", ".join(config.project_roots(pyproject))


def lower_script(
    pyproject: Path,
    name: str,
    bridge: Any = None,
    ffi: list[Any] | None = None,
    target: str | None = None,
    dep_roots: list[Path] | None = None,
    dep_lane_report: dict[str, dict[str, str]] | None = None,
    resource_root: str = "",
    compile_config: Any = None,
    staged_data: list[tuple[Path, bytes]] | None = None,
    bridged: bool = False,
) -> tuple[dict[str, Any], str]:
    """The IR for one console script's binary.

    `lower_directory` does the tree walk and the program shape; the console
    script's module plays the `__main__` role, so the walk starts there and
    the module bodies run in CPython's import order.

    The IR entry is a synthesized no-argument wrapper named `main` that
    calls the console script's `module:attr` and returns its value as the
    process exit code, the contract the generated console script has
    (`sys.exit(main())`). A module-level script body in the entry module is
    the fallback when the attribute is not a lowered function.

    The remaining arguments are the main compile pipeline's (issue #1467):
    FFI manifests, the cross-compile triple, the resolved dependency roots
    and lane report, the staged data root, the loaded config and the
    program's staged data files. Project mode adds no lowering of its own:
    a console script compiles exactly the way a program directory does.
    """

    spec = script_entry(pyproject, name)
    module, attr = spec.split(":")
    entry_file = script_file(pyproject, module)
    root = _tree_root(entry_file, module, pyproject)
    prefix = prefix_of(module, root)
    merged, _source = lower_directory(
        root,
        program_mode=True,
        bridge=bridge,
        entry=module,
        prefix=prefix,
        ffi=ffi,
        target=target,
        dep_roots=dep_roots,
        dep_lane_report=dep_lane_report,
        resource_root=resource_root,
        config=compile_config,
        staged_data=staged_data,
        bridged=bridged,
        entry_attr=attr,
    )
    tset(merged, "sourceFile", str(entry_file))
    _retarget_entry(merged, module, attr)
    return merged, ""


def tree_root(pyproject: Path, module: str) -> Path:
    """The compile unit of a console script: the directory the tree walk covers.

    A module inside a package lowers with its package; a top-level module
    lowers with the first project root. The compile pipeline reads this as
    its `source`, so dependency discovery, import scans and the checker see
    the same tree `lower_script` lowers.
    """

    return _tree_root(script_file(pyproject, module), module, pyproject)


def script_file(pyproject: Path, module: str) -> Path:
    """The entry module's file, resolved against the project's roots."""

    base = pyproject.parent
    for root in config.project_roots(pyproject):
        candidate: Path = base / root / Path("/".join(module.split(".")) + ".py")
        if candidate.is_file():
            return candidate
        package: Path = base / root / Path("/".join(module.split("."))) / "__init__.py"
        if package.is_file():
            return package
    raise ProjectError(f"{pyproject}: {module} not found under the project roots {roots_note(pyproject)}")


def prefix_of(module: str, root: Path) -> str:
    """The dotted package prefix the tree's modules carry.

    The walk root is the entry module's package (``src/mylib`` for
    ``mylib.hello``), so the prefix is that package's name; a top-level
    module walked from the project root carries no prefix.
    """

    parts = module.split(".")
    if len(parts) > 1:
        # The module sits in a package: the tree root is that package.
        return parts[-2] if parts[-1] != "__init__" else parts[-1]
    # A top-level module: the tree root is the module's own directory.
    return root.name if (root / "__init__.py").is_file() else ""


def _tree_root(entry_file: Path, module: str, pyproject: Path) -> Path:
    """The directory lower_directory walks: the entry's package root.

    A module file inside a package lowers with its package (relative imports
    keep working); a top-level module lowers with the project root.
    """

    base = pyproject.parent
    roots = config.project_roots(pyproject)
    parts = module.split(".")
    # A module inside a package lowers with its package; a package module
    # lowers with its own directory.
    tail = parts[:-1] if len(parts) > 1 else parts
    root: Path = base / roots[0] / Path("/".join(tail))
    if (root / "__init__.py").is_file():
        return root
    if len(parts) > 1:
        parent: Path = base / roots[0] / Path("/".join(parts[:-1]))
        if (parent / "__init__.py").is_file():
            return parent
    return (base / roots[0]) if (base / roots[0]).is_dir() else base


def _retarget_entry(merged: dict[str, Any], module: str, attr: str) -> None:
    """Point the IR entry at the console script's contract.

    The lowered tree's entry is the entry module's script body (`__main__`
    in program mode). A console script runs the attribute and exits with
    its return value, so the entry becomes a synthesized `main` wrapper
    around `module.attr` when that function lowered. Without the function,
    the entry module's own script body is the binary: its live statements
    are the script the module runs at import time.
    """

    functions = _items(merged, "functions")
    names = {_opt_str(fn, "name") for fn in functions}
    target = f"{module}.{attr}"
    if target not in names:
        return
    # CPython runs the entry module's body at import, then calls the
    # attribute. The synthesized `main` does both, in that order: the
    # module's own entry function (`__entry__` or `main`) first, then the
    # attribute, whose return value is the process exit code.
    span_rec: dict[str, Any] = {}
    tset(span_rec, "file", _opt_str(merged, "sourceFile"))
    tset(span_rec, "line", 1)
    tset(span_rec, "col", 1)
    tset(span_rec, "endLine", 1)
    tset(span_rec, "endCol", 1)
    span = dict_to_span(span_rec)
    body: list[dict[str, Any]] = []
    script_entry = _opt_str(merged, "entry")
    script_fn: dict[str, Any] | None = None
    for fn in functions:
        if _opt_str(fn, "name") == script_entry:
            script_fn = fn
            break
    if script_fn is not None and script_entry != target:
        ret_kind: str = _kind(_return_type(script_fn))
        if ret_kind == "int" or ret_kind == "none":
            body.append(_expr_call(_ir.function_callee(script_entry), [], _ir.t_leaf(ret_kind), span, ""))
    body.append(
        _expr_call(
            _ir.module_callee("sys", "exit"),
            [_call(_ir.function_callee(target), [], _ir.t_leaf("int"), span, "")],
            _ir.t_leaf("none"),
            span,
            "exit",
        )
    )
    functions.append(
        {
            "name": "main",
            "params": [],
            "returnType": _none_type(),
            "locals": [],
            "body": body,
        }
    )
    tset(merged, "entry", "main")


def _call(callee: IrNode, args: list[IrNode], typ: T, span: Span, symbol: str) -> IrNode:
    """The typed call node the console-script wrapper emits."""

    return _ir.call(callee, args, typ, span, symbol, "", -1)


def _expr_call(callee: IrNode, args: list[IrNode], typ: T, span: Span, symbol: str) -> dict[str, Any]:
    """The expr-statement wrapping one typed call, as dict IR."""

    stmt: dict[str, Any] = _ir.expr_stmt(_call(callee, args, typ, span, symbol), span)
    return stmt
