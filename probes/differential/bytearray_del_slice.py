# SPDX-License-Identifier: Apache-2.0
"""Contiguous slice deletion removes bytearray windows in place."""


def low() -> int:
    print("low")
    return 1


def high() -> int:
    print("high")
    return 4


def main() -> int:
    ba = bytearray([0, 1, 2, 3, 4, 5, 6, 7, 8, 9])
    del ba[1:4]
    print(len(ba))
    print(ba[0])
    print(ba[1])
    print(ba[6])
    del ba[:2]
    print(len(ba))
    print(ba[0])
    del ba[-2:]
    print(len(ba))
    print(ba[0])
    print(ba[2])
    del ba[20:30]
    print(len(ba))
    alias = ba
    del alias[low() : high()]
    print(len(ba))
    print(ba[0])
    del ba[:]
    print(len(ba))
    return 0


print(main())
