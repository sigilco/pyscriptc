# SPDX-License-Identifier: Apache-2.0
"""repr, str, print and plain interpolation of a bytearray."""


def main() -> int:
    b = bytearray([97, 98, 99])
    print(repr(b))
    print(str(b))
    print(b)
    print(f"{b}")
    b.append(10)
    b.append(255)
    print(repr(b))
    print(str(b))
    print(repr(bytearray(0)))
    q = bytearray([97, 39, 98, 34, 99, 10, 255])
    print(repr(q))
    return 0


print(main())
