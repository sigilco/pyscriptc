# SPDX-License-Identifier: Apache-2.0
"""bytearray repetition copies freshly or mutates in place."""


def main() -> int:
    ba = bytearray([97, 98, 255])
    rb = ba * 3
    print(len(ba))
    print(len(rb))
    print(rb[0])
    print(rb[2])
    print(rb[3])
    print(rb[5])
    print(rb[8])
    rb[0] = 120
    print(ba[0])
    print(rb[0])
    z = ba * 0
    print(len(z))
    neg = ba * -2
    print(len(neg))
    n = 2
    rr = n * ba
    print(len(rr))
    print(rr[0])
    print(rr[3])
    empty = bytearray(0)
    print(len(empty * 100))
    big = bytearray([1, 2, 3, 4, 5])
    wb = big * 7
    print(len(wb))
    print(wb[0])
    print(wb[4])
    print(wb[5])
    print(wb[34])
    ib = big
    big *= 7
    print(len(ib))
    print(ib[0])
    print(ib[4])
    print(ib[5])
    print(ib[34])
    alias = ba
    ba *= 3
    print(len(alias))
    print(alias[0])
    print(alias[3])
    print(alias[8])
    ba *= 1
    print(len(alias))
    ba *= 0
    print(len(alias))
    eb = bytearray(0)
    eb *= 4
    print(len(eb))
    return 0


print(main())
