# SPDX-License-Identifier: Apache-2.0
"""Large dict insertion and lookup workload for the baseline data gate."""

from __future__ import annotations


def bench(n: int) -> int:
    total: int = 0
    round_index: int = 0
    while round_index < 4:
        d: dict[int, int] = {}
        i: int = 0
        while i < n:
            d[i] = i
            i = i + 1
        hits: int = 0
        j: int = 0
        while j < n:
            if j in d:
                hits = hits + 1
            j = j + 1
        total = total + hits + len(d)
        round_index = round_index + 1
    return total
