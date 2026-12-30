# SPDX-License-Identifier: Apache-2.0
# Divergence 73 (issue #413): a union carrying an unsupported arm still
# erases to its first arm. CPython keeps the union at run time only through
# annotations, which it does not evaluate, so the program runs there; here
# the slot carries the first arm's layout, so a call that passes the tuple
# arm's value stops the compile with PS1003.
def take(x: int | tuple[int, str]) -> int:
    return 1


def run() -> int:
    print(take((1, "five")))
    return 0


run()
