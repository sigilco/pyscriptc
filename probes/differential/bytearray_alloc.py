"""Bytearray allocation capacity invariants and live mutation discipline."""


def main() -> int:
    b = bytearray()
    print(b.__alloc__() == 0)
    n = 0
    while n < 32:
        b += b"x"
        print(b.__alloc__() >= len(b))
        n += 1
    b.clear()
    print(b.__alloc__() >= len(b))
    return 0


print(main())
