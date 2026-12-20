# SPDX-License-Identifier: Apache-2.0
"""Divergence 129: print formats its list argument before the sibling
argument's mutation where CPython formats the live object after."""


def probe_main() -> None:
    xs: list[int] = [1, 2, 3]
    print(xs, xs.pop())


probe_main()
