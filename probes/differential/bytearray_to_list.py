# SPDX-License-Identifier: Apache-2.0
"""list(bytearray) copies the byte values into a fresh int list."""


def side() -> bytearray:
    print("side")
    return bytearray([120])


def main() -> int:
    print(list(bytearray(0)))
    print(list(bytearray([97, 98, 255])))
    ba = bytearray([1, 2, 3])
    xs = list(ba)
    ba.append(4)
    xs[0] = 9
    print(xs)
    print(len(ba))
    print(list(side()))
    return 0


print(main())
