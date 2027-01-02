# SPDX-License-Identifier: Apache-2.0
"""Worker validation and exception propagation across the pool boundary (issue #2751)."""

from pyscriptc import pool_map


def double(x: int) -> int:
    return x * 2


def fail_on_three(x: int) -> int:
    if x == 3:
        raise ValueError("three")
    return x * 2


try:
    print(pool_map(double, [1], 0))
except ValueError as exc:
    print("caught", exc)
try:
    print(pool_map(fail_on_three, [1, 2, 3, 4], 2))
except ValueError as exc:
    print("caught", exc)
print(pool_map(double, [10, 20], 2))
