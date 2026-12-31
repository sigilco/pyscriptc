def source() -> bytes:
    print("source")
    return b"abc"


def main() -> int:
    x = b"abc"
    y = bytes(memoryview(x))
    z = bytes(memoryview(source()))
    empty_source = b""
    empty = bytes(memoryview(empty_source))
    zero_source = bytes(0)
    zero = bytes(memoryview(zero_source))
    print(y == x, y is x, repr(y))
    print(z == x, z is x, repr(z))
    print(len(empty), empty is empty_source, repr(empty))
    print(len(zero), zero is zero_source, repr(zero))
    return 0


print(main())
