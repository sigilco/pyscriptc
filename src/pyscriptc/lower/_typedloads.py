"""The `pyscriptc` compat-module spellings as compile-time intrinsics.

One `pyscriptc` package ships both sides of the superset spellings: under
CPython `typed_loads`/`Field`/`AfterValidator` are ordinary Python in the
package itself, so the same file runs interpreted; the compiler recognizes
the identical spellings and lowers them natively. The import the program
carries for CPython's sake is dropped here — there is no module to compile,
the names are intrinsic — and the call lowers through the same typed-parse
machinery the json codec already uses.

The spelling is the from-import, the same rule `pyscriptc.service` sets:
`from pyscriptc import typed_loads`. Anything else the import carries —
a bare `import pyscriptc`, a submodule, a typo — passes through to the
ordinary module machinery untouched, so the compiler compiling its own
tree is unaffected and user programs read the same island-lane verdict
they always did.
"""

from __future__ import annotations

import ast

COMPAT_MODULE = "pyscriptc"
COMPAT_MEMBERS = {"typed_loads", "typed_dumps", "Field", "AfterValidator", "db_query", "db_query_one", "db_execute"}


def scan_compat_imports(tree: ast.Module) -> tuple[dict[str, str], list[ast.stmt]]:
    """The local names the compat spellings are bound under — local name to
    intrinsic name — plus the import statements to drop.

    `Field` and `AfterValidator` bind nothing the lowering reads — the
    Annotated-metadata scan recognizes them by name already — but their
    import drops the same way, since the program carries it for CPython.
    Only the compat spellings intercept: any other member stays on the
    import, which the ordinary module machinery then answers — the
    compiler compiling its own tree imports the real submodules, and a
    user program fencing there reads the same unknown-module verdict it
    always did.
    """
    names: dict[str, str] = {}
    drop: list[ast.stmt] = []
    for stmt in tree.body:
        if not (isinstance(stmt, ast.ImportFrom) and stmt.module == COMPAT_MODULE and not stmt.level):
            continue
        keep = []
        for alias in stmt.names:
            if alias.name in COMPAT_MEMBERS:
                if alias.name in {"typed_loads", "typed_dumps", "db_query", "db_query_one", "db_execute"}:
                    names[alias.asname or alias.name] = alias.name
            else:
                keep.append(alias)
        if not keep:
            drop.append(stmt)
        elif len(keep) != len(stmt.names):
            stmt.names = keep
    return names, drop


def rewrite_compat_imports(tree: ast.Module) -> ast.Module:
    """Drop the compat imports from the tree the lowering accepts."""
    _names, drop = scan_compat_imports(tree)
    if not drop:
        return tree
    drop_ids = {id(stmt) for stmt in drop}
    tree.body = [stmt for stmt in tree.body if id(stmt) not in drop_ids]
    return tree
