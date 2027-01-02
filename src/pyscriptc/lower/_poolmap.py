# SPDX-License-Identifier: Apache-2.0
"""The pool veneer's compile-time desugar (issue #2751).

`pool_map(fn, xs, workers)` is a compile-time intrinsic of the `pyscriptc`
package: under CPython it runs as ordinary Python in `_runtime_pool`; the
compiler rewrites each program that imports it into the proven generic
chunked-worker composition over `threading.Thread` — the same logic both
worlds execute. The composition is synthesized once as a pair of generic
definitions, and the instantiation machinery specializes it per call
site, so no new IR machinery exists for the veneer at all.

The composition, honestly: the input list is copied before the workers
start, each worker receives a fresh output slice and error slot and only
the worker writes them, the caller reads them only after `join()`,
results concatenate in input order, and the earliest input-order worker
exception re-raises as a ValueError carrying the original message — the
exception object itself cannot cross the thread boundary in the subset,
so the type narrows where CPython re-raises the original object.
"""

from __future__ import annotations

import ast

_WORKER_SOURCE = """def __ps_pool_worker(
    fn: Callable[[__ps_pool_T], __ps_pool_R],
    xs: list[__ps_pool_T],
    lo: int,
    hi: int,
    results: list[list[__ps_pool_R]],
    errs: list[str],
    index: int,
) -> None:
    mine: list[__ps_pool_R] = []
    i: int = lo
    while i < hi:
        try:
            mine.append(fn(xs[i]))
        except Exception as exc:
            errs[index] = str(exc)
        i = i + 1
    results[index] = mine
"""

_POOL_SOURCE = """def __ps_pool_map(
    fn: Callable[[__ps_pool_T], __ps_pool_R], xs: list[__ps_pool_T], workers: int
) -> list[__ps_pool_R]:
    if workers < 1:
        raise ValueError("workers must be at least 1")
    snap: list[__ps_pool_T] = list(xs)
    n: int = len(snap)
    out: list[__ps_pool_R] = []
    if n == 0:
        return out
    results: list[list[__ps_pool_R]] = []
    errs: list[str] = []
    w: int = 0
    while w < workers:
        empty: list[__ps_pool_R] = []
        results.append(empty)
        errs.append("")
        w = w + 1
    chunk: int = (n + workers - 1) // workers
    threads: list[threading.Thread] = []
    w = 0
    while w < workers:
        lo: int = w * chunk
        hi: int = lo + chunk
        if hi > n:
            hi = n
        if lo < n:
            t: threading.Thread = threading.Thread(target=__ps_pool_worker, args=(fn, snap, lo, hi, results, errs, w))
            threads.append(t)
            t.start()
        w = w + 1
    for th in threads:
        th.join()
    first_err: str = ""
    for e in errs:
        if e != "" and first_err == "":
            first_err = e
    if first_err != "":
        raise ValueError(first_err)
    for part in results:
        for v in part:
            out.append(v)
    return out
"""


_GENERIC_PREAMBLE = """import threading
from collections.abc import Callable
from typing import TypeVar

__ps_pool_T = TypeVar("__ps_pool_T")
__ps_pool_R = TypeVar("__ps_pool_R")
"""


def _typed_defs() -> list[ast.stmt]:
    """The composition as generic subset definitions, parsed from the
    probe-proven sources above."""
    return ast.parse(_GENERIC_PREAMBLE + _WORKER_SOURCE + _POOL_SOURCE).body


def rewrite_pool_map(tree: ast.Module, names: dict[str, str]) -> tuple[ast.Module, bool]:
    """Rewrite the pool veneer spelling into the synthesized composition.

    `names` is the compat-import scan's local-name to intrinsic table.
    Returns the tree plus whether the desugar ran. Every local spelling
    of the import (`from pyscriptc import pool_map` or `as`-renamed)
    rewrites; a program that never imports the veneer is untouched.
    """
    locals_seen = {local for local, intrinsic in names.items() if intrinsic == "pool_map"}
    if not locals_seen:
        return tree, False

    used = False

    def _rewrite(node: ast.AST) -> None:
        nonlocal used
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            if not isinstance(child.func, ast.Name):
                continue
            if child.func.id not in locals_seen:
                continue
            child.func = ast.Name(id="__ps_pool_map", ctx=ast.Load())
            used = True

    for stmt in tree.body:
        _rewrite(stmt)

    if not used:
        return tree, False

    tree.body.extend(_typed_defs())
    return tree, True
