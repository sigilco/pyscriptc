# SPDX-License-Identifier: Apache-2.0
"""The pure-Python half of `pyscriptc.pool_map` (issue #2751).

Under CPython this module is the implementation: one structured
chunked-worker composition over `threading.Thread`. Under pyscriptc the
compiler desugars the call to the same composition in the static subset,
so both worlds execute one logic. The ownership boundary, honestly: the
input snapshot is shallow, scalar immutable values are the supported safe
case, and callers must not mutate element objects concurrently.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")
R = TypeVar("R")


def _worker(
    fn: Callable[[T], R],
    xs: list[T],
    lo: int,
    hi: int,
    results: list[list[R]],
    errs: list[BaseException | None],
    index: int,
) -> None:
    mine: list[R] = []
    for i in range(lo, hi):
        try:
            mine.append(fn(xs[i]))
        except Exception as exc:
            errs[index] = exc
    results[index] = mine


def pool_map(fn: Callable[[T], R], xs: list[T], workers: int) -> list[R]:
    """Apply `fn` to every element of `xs` across `workers` threads.

    The input list is copied before the workers start, so later caller
    mutation cannot retroactively change the scheduled work. Each worker
    receives a fresh output slice and error slot; only the worker writes
    them, and the caller reads them only after `join()`. Results
    concatenate in input order. A worker exception is captured, all
    workers are joined, and the earliest input-order exception is
    re-raised by the caller. `workers < 1` raises ValueError; an empty
    input returns [].
    """
    if workers < 1:
        raise ValueError("workers must be at least 1")
    snap = list(xs)
    n = len(snap)
    if n == 0:
        return []
    results: list[list[R]] = [[] for _ in range(workers)]
    errs: list[BaseException | None] = [None] * workers
    chunk = (n + workers - 1) // workers
    threads: list[threading.Thread] = []
    for w in range(workers):
        lo = w * chunk
        hi = min(lo + chunk, n)
        if lo < n:
            t = threading.Thread(target=_worker, args=(fn, snap, lo, hi, results, errs, w))
            threads.append(t)
            t.start()
    for t in threads:
        t.join()
    for err in errs:
        if err is not None:
            raise err
    out: list[R] = []
    for part in results:
        out.extend(part)
    return out
