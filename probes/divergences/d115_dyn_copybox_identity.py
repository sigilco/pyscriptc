# SPDX-License-Identifier: Apache-2.0
"""A concrete container copy-boxes into the dynamic sum (issue #1611), so the
boxed value is a copy: mutating the original after the box is invisible to
the cell, where CPython's shared object shows the mutation."""


def run() -> None:
    ys: list[int] = [1, 2]
    obj: object = ys
    ys.append(3)
    if isinstance(obj, list):
        print(len(obj))
    print(len(ys))


run()
