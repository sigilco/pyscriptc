# SPDX-License-Identifier: Apache-2.0
"""bytearray slice assignment validates int-list sources before splicing."""


def side() -> list[int]:
    print("side")
    return [120]


def badside() -> list[int]:
    print("badside")
    return [50, 256]


def recv() -> bytearray:
    print("recv")
    return bytearray([1, 2, 3])


def low() -> int:
    print("low")
    return 1


def high() -> int:
    print("high")
    return 3


def main() -> int:
    empty: list[int] = []
    ba = bytearray([0, 1, 2, 3, 4, 5])
    alias = ba
    ba[1:3] = [9, 8, 7]
    print(len(alias))
    print(alias[0])
    print(alias[1])
    print(alias[3])
    print(alias[6])
    ba[:0] = range(100, 102)
    print(len(alias))
    print(alias[0])
    print(alias[2])
    ba[-2:] = side()
    print(len(alias))
    print(alias[len(alias) - 1])
    ba[2:4] = empty
    print(len(alias))
    print(alias[2])
    ba[1:2] = []
    print(len(alias))
    print(alias[1])
    bad = bytearray([1, 2, 3])
    vals = [50, 256, 51]
    try:
        bad[1:2] = vals
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    print(len(bad))
    print(bad[0])
    print(bad[1])
    print(bad[2])
    try:
        recv()[low() : high()] = badside()
        print("order-miss")
    except ValueError:
        print("order-hit")
    return 0


print(main())
