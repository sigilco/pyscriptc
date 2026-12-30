# SPDX-License-Identifier: Apache-2.0
"""The pure-Python half of the compile-native worker-pool veneer.

One spelling, two worlds: under CPython `pool_map` is ordinary Python over
stdlib threads, and the compiler recognizes the identical spelling and
lowers the same chunked worker composition natively.

The ownership boundary is deliberate: the input list is copied before any
worker starts, each worker writes only its own output slice and error slot,
and the caller reads those slots only after joining every worker. The copy
is shallow, so immutable scalar elements are the safe supported case; a
caller that mutates element objects concurrently owns that race.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")
U = TypeVar("U")


def pool_map(fn: Callable[[T], U], xs: list[T], workers: int) -> list[U]:
    """Map `fn` over a snapshot of `xs` with joined worker threads.

    Results concatenate in input order. A worker exception is captured, all
    workers are joined, and the first exception in input order is raised by
    the calling thread.
    """
    if workers < 1:
        raise ValueError("pool_map workers must be at least 1")
    items = list(xs)
    n = len(items)
    if n == 0:
        return []
    count = min(workers, n)
    partials: list[list[U]] = [[] for _ in range(count)]
    errors: list[list[Exception]] = [[] for _ in range(count)]

    def worker(index: int, start: int, stop: int) -> None:
        try:
            for item_index in range(start, stop):
                partials[index].append(fn(items[item_index]))
        except Exception as exc:
            errors[index].append(exc)

    threads: list[threading.Thread] = []
    for index in range(count):
        start = (n * index) // count
        stop = (n * (index + 1)) // count
        thread = threading.Thread(target=worker, args=(index, start, stop))
        thread.start()
        threads.append(thread)
    for thread in threads:
        thread.join()
    for error_part in errors:
        if error_part:
            raise error_part[0]
    out: list[U] = []
    for result_part in partials:
        out.extend(result_part)
    return out
