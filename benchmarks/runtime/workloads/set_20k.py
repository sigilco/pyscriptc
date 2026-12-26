# SPDX-License-Identifier: Apache-2.0
"""Large set insertion and iteration workload for the baseline data gate."""

from __future__ import annotations


def bench(n: int) -> int:
    total: int = 0
    round_index: int = 0
    while round_index < 6:
        s: set[int] = set()
        i: int = 0
        while i < n:
            s.add(i)
            i = i + 1
        round_total: int = 0
        for item in s:
            round_total = round_total + item
        total = total + round_total + len(s)
        round_index = round_index + 1
    return total
