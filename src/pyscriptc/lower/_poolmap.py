# SPDX-License-Identifier: Apache-2.0
"""The pool-map veneer's compile-time desugar (issue #2751).

`pool_map(fn, xs, workers)` is a compile-time intrinsic of the `pyscriptc`
package: under CPython it runs as ordinary Python in `_runtime_pool`, while
the compiler rewrites each call into one synthesized generic helper. The
helper is the probe-proven composition of list snapshot, contiguous chunks,
joined worker threads, per-worker output slots and caller-side exception
propagation, so the intrinsic adds no new IR or runtime ABI surface.

The ownership boundary is structural rather than a proof type: input list
mutation after submission cannot affect the copied schedule, every worker
writes only its own output and error slots, and the caller reads those slots
only after join. The snapshot is shallow; mutable element objects remain the
caller's ownership responsibility.
"""

from __future__ import annotations

import ast

from pyscriptc.errors import span_of
from pyscriptc.lower._core import Fence

POOL_MEMBERS = {"pool_map"}
_HELPER = "__ps_pool_map_impl"

_SUPPORT_SOURCE = """
__ps_pool_T = TypeVar("__ps_pool_T")
__ps_pool_U = TypeVar("__ps_pool_U")


class __ps_pool_Work:
    def __init__(self, index: int, start: int, stop: int) -> None:
        self.index = index
        self.start = start
        self.stop = stop


def __ps_pool_map_impl(
    fn: Callable[[__ps_pool_T], __ps_pool_U], xs: list[__ps_pool_T], workers: int
) -> list[__ps_pool_U]:
    if workers < 1:
        raise ValueError("pool_map workers must be at least 1")
    items: list[__ps_pool_T] = xs.copy()
    n: int = len(items)
    if n == 0:
        return []
    count: int = workers
    if count > n:
        count = n
    partials: list[list[__ps_pool_U]] = []
    errors: list[list[Exception]] = []
    z: int = 0
    while z < count:
        empty_part: list[__ps_pool_U] = []
        empty_errs: list[Exception] = []
        partials.append(empty_part)
        errors.append(empty_errs)
        z += 1

    def worker(work: __ps_pool_Work) -> None:
        part: list[__ps_pool_U] = partials[work.index]
        errs: list[Exception] = errors[work.index]
        i: int = work.start
        try:
            while i < work.stop:
                part.append(fn(items[i]))
                i += 1
        except Exception as exc:
            errs.append(exc)

    threads: list[threading.Thread] = []
    w: int = 0
    while w < count:
        start: int = (n * w) // count
        stop: int = (n * (w + 1)) // count
        t: threading.Thread = threading.Thread(target=worker, args=(__ps_pool_Work(w, start, stop),))
        t.start()
        threads.append(t)
        w += 1
    for t in threads:
        t.join()
    for err_part in errors:
        if err_part:
            raise err_part[0]
    out: list[__ps_pool_U] = []
    for result_part in partials:
        out.extend(result_part)
    return out
"""


def _support_nodes() -> list[ast.stmt]:
    module = ast.parse(_SUPPORT_SOURCE)
    nodes = list(module.body)
    for node in nodes:
        # These nodes have no source span in the user file. The island seed
        # extractor must unparse them rather than slice the user source by
        # their synthetic line numbers (the pool counterpart of issue #2754).
        node._pyscriptc_synthesized = True
    return nodes


def _call_slots(node: ast.Call) -> list[ast.expr] | None:
    """The positional fn/xs/workers slots for a supported spelling.

    Keywords bind by their public names so the interpreted and compiled
    spellings accept the same call shape. A spelling the rewrite cannot
    bind statically answers None here; the caller fences it rather than
    dropping the compile-time import and leaving a broken island fallback.
    """
    names = ["fn", "xs", "workers"]
    slots: list[ast.expr | None] = [None, None, None]
    if len(node.args) > 3 or any(isinstance(arg, ast.Starred) for arg in node.args):
        return None
    for index, arg in enumerate(node.args):
        slots[index] = arg
    seen: set[str] = set()
    for keyword in node.keywords:
        if keyword.arg not in names or keyword.arg in seen:
            return None
        index = names.index(keyword.arg)
        if slots[index] is not None:
            return None
        seen.add(keyword.arg)
        slots[index] = keyword.value
    if any(slot is None for slot in slots):
        return None
    return [slot for slot in slots if slot is not None]


def rewrite_pool_maps(tree: ast.Module, names: dict[str, str], filename: str) -> ast.Module:
    """Rewrite every imported `pool_map` spelling into the helper call."""
    local_names = {local for local, intrinsic in names.items() if intrinsic in POOL_MEMBERS}
    if not local_names:
        return tree

    found = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id not in local_names:
            continue
        slots = _call_slots(node)
        if slots is None:
            raise Fence(
                "PS2002",
                "pool_map takes fn, xs and workers, each exactly once",
                span_of(node, filename),
                None,
            )
        replacement = ast.Name(id=_HELPER, ctx=ast.Load())
        node.func = ast.copy_location(replacement, node.func)
        node.args = slots
        node.keywords = []
        found = True

    if not found:
        return tree

    # The synthesized helper needs only these three imports. Duplicate imports
    # are harmless in both Python and the compiler's module scan, and keeping
    # them unconditional avoids depending on which spelling the user chose.
    insert_at = 0
    if (
        tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        and isinstance(tree.body[0].value.value, str)
    ):
        insert_at = 1
    while insert_at < len(tree.body):
        stmt = tree.body[insert_at]
        if not (isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__" and not stmt.level):
            break
        insert_at += 1
    threading_import = ast.Import(names=[ast.alias(name="threading")])
    callable_import = ast.ImportFrom(module="collections.abc", names=[ast.alias(name="Callable")], level=0)
    typevar_import = ast.ImportFrom(module="typing", names=[ast.alias(name="TypeVar")], level=0)
    for node in (threading_import, callable_import, typevar_import):
        node._pyscriptc_synthesized = True
    tree.body.insert(insert_at, threading_import)
    tree.body.insert(insert_at + 1, callable_import)
    tree.body.insert(insert_at + 2, typevar_import)
    tree.body.extend(_support_nodes())
    # The import statements above are constructed rather than parsed. Give
    # every synthesized node a location so entry splitting and diagnostics
    # can treat the rewritten tree like the parser-produced tree.
    for node in ast.walk(tree):
        if not hasattr(node, "lineno"):
            node.lineno = 1
            node.col_offset = 0
            node.end_lineno = 1
            node.end_col_offset = 0
    return tree
