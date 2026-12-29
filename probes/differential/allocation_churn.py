# SPDX-License-Identifier: Apache-2.0
"""Allocation churn keeps exact behavior when the wasm root set is skipped.

Lists and strings are the hot small-object shapes. The checksum forces every
allocation to be constructed and read rather than optimized away as dead work.
"""


def run() -> int:
    total: int = 0
    for i in range(2000):
        xs: list[int] = [i]
        text: str = str(i)
        total += xs[0] + len(text)
    return total


print(run())
