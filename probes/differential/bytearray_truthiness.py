# SPDX-License-Identifier: Apache-2.0
"""A bytearray is truthy exactly when it holds at least one byte."""


def main() -> int:
    empty = bytearray(0)
    full = bytearray([1])
    print(bool(empty))
    print(bool(full))
    if full:
        print("if-hit")
    if empty:
        print("bad")
    else:
        print("else-hit")
    print(not empty)
    print(not full)
    print(bool(full and bytearray([2])))
    print(bool(empty and full))
    print(bool(empty or bytearray([2])))
    print(bool(full or empty))
    count = 0
    while full and count < 1:
        print("while-hit")
        count = count + 1
    return 0


print(main())
