# SPDX-License-Identifier: Apache-2.0
"""The pool veneer desugars to the chunked-worker composition (issue #2751)."""

from pyscriptc import pool_map


def double(x: int) -> int:
    return x * 2


def shout(x: str) -> str:
    return x.upper()


print(pool_map(double, [1, 2, 3, 4, 5], 2))
empty_in: list[int] = []
print(pool_map(double, empty_in, 3))
print(pool_map(double, [7], 1))
print(pool_map(shout, ["a", "bb", "ccc"], 2))
