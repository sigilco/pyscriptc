"""The `pyscriptc` compat-module spellings as compile-time intrinsics.

One `pyscriptc` package ships both sides of the superset spellings: under
CPython `typed_loads`/`Field`/`AfterValidator` are ordinary Python in the
package itself, so the same file runs interpreted; the compiler recognizes
the identical spellings and lowers them natively. The import the program
carries for CPython's sake is dropped here — there is no module to compile,
the names are intrinsic — and the call lowers through the same typed-parse
machinery the json codec already uses.

The spelling is the from-import, the same rule `pyscriptc.service` sets:
`from pyscriptc import typed_loads`. A bare `import pyscriptc` binds the
compiler package itself, which compiled code cannot spell through, so it
fences naming the from-import form.
"""

from __future__ import annotations

import ast

from pyscriptc.errors import span_of
from pyscriptc.lower._core import Fence

COMPAT_MODULE = "pyscriptc"
COMPAT_MEMBERS = {"typed_loads", "typed_dumps", "Field", "AfterValidator"}


def scan_compat_imports(tree: ast.Module) -> tuple[dict[str, str], list[ast.stmt]]:
    """The local names the compat spellings are bound under — local name to
    intrinsic name — plus the import statements to drop.

    `Field` and `AfterValidator` bind nothing the lowering reads — the
    Annotated-metadata scan recognizes them by name already — but their
    import drops the same way, since the program carries it for CPython.
    Any other member of the compiler package is not a compat spelling and
    fences: compiled code cannot import the compiler.
    """
    names: dict[str, str] = {}
    drop: list[ast.stmt] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == COMPAT_MODULE and not stmt.level:
            for alias in stmt.names:
                if alias.name not in COMPAT_MEMBERS:
                    raise Fence(
                        "PS2002",
                        f"pyscriptc.{alias.name} is not a compat spelling; the compile-native layer is "
                        "typed_loads, typed_dumps, Field and AfterValidator",
                        span_of(stmt, ""),
                        None,
                    )
                if alias.name in {"typed_loads", "typed_dumps"}:
                    names[alias.asname or alias.name] = alias.name
            drop.append(stmt)
        elif isinstance(stmt, ast.Import) and any(a.name == COMPAT_MODULE for a in stmt.names):
            raise Fence(
                "PS2002",
                "the compile-native layer spells `from pyscriptc import typed_loads` — a bare "
                "`import pyscriptc` binds the compiler package, which compiled code cannot spell through",
                span_of(stmt, ""),
                None,
            )
    return names, drop


def rewrite_compat_imports(tree: ast.Module) -> ast.Module:
    """Drop the compat imports from the tree the lowering accepts."""
    _names, drop = scan_compat_imports(tree)
    if not drop:
        return tree
    drop_ids = {id(stmt) for stmt in drop}
    tree.body = [stmt for stmt in tree.body if id(stmt) not in drop_ids]
    return tree
