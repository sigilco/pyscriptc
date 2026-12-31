# SPDX-License-Identifier: Apache-2.0
"""bytearray.extend copies int-list and materialized-range byte values in order."""


def side() -> list[int]:
    print("side")
    return [120]


def main() -> int:
    empty: list[int] = []
    ba = bytearray([97])
    ba.extend(empty)
    print(len(ba))
    ba.extend([98, 255])
    print(len(ba))
    print(ba[0])
    print(ba[2])
    ba.extend(range(100, 102))
    print(len(ba))
    print(ba[3])
    print(ba[4])
    ba.extend(side())
    print(len(ba))
    print(ba[5])
    bb = bytearray([1])
    vals = [256]
    try:
        bb.extend(vals)
    except ValueError:
        print("caught")
    print(len(bb))
    cc = bytearray([1])
    partial = [50, 256, 51]
    try:
        cc.extend(partial)
    except ValueError:
        print("atomic-caught")
    print(len(cc))
    if len(cc) > 1:
        print("bad-partial")
    else:
        print("no-partial")
    return 0


print(main())
