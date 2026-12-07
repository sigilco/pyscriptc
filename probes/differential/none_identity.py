# ruff: noqa: E711 - the == None spellings are the construct under test
# SPDX-License-Identifier: Apache-2.0
"""`x is None` and `x == None` fold to the constant on non-optional values."""

import sys


def run() -> int:
    xs: list[int] = [1, 2]
    d: dict[str, int] = {"a": 1}
    print(xs is None, xs is not None, d is None, d is not None)
    print(xs == None, xs != None, d == None, d != None)
    print(None is None, None == None)
    n: int = 0
    if xs is None:
        n = 1
    if d is not None:
        n = n + 10
    print(n)
    return 0


sys.exit(run())
