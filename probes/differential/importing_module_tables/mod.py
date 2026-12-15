# SPDX-License-Identifier: Apache-2.0
"""The importing module of the #1939 probe: an import plus closed tables.
See __main__.py for the probe contract.
"""

from leaf import X

TABLE = {"a": 1, "b": 2}
WIDTHS = [1, 1, 1, 1, 1, 1, 1, 2, 1, 1]
PAIR = ("x", "y")


def lookup(k: str) -> int:
    if k in TABLE:
        return TABLE[k]
    return X


def digit_width(d: int) -> int:
    if 0 <= d < len(WIDTHS):
        return WIDTHS[d]
    return 0


def first_two() -> str:
    return PAIR[0] + PAIR[1]
