# SPDX-License-Identifier: Apache-2.0
"""bytearray identity is the object's address, not equal content."""


def main() -> int:
    ba = bytearray([97, 98])
    alias = ba
    copy = bytearray(ba)
    other = bytearray([97, 98])
    different = bytearray([97, 99])
    print(ba is alias)
    print(alias is ba)
    print(ba is copy)
    print(copy is ba)
    print(ba is other)
    print(other is ba)
    print(ba is different)
    print(ba is not alias)
    print(ba is not copy)
    print(copy is not other)
    alias[0] = 120
    print(ba[0])
    print(copy[0])
    print(ba is alias)
    return 0


print(main())
