def source() -> bytes:
    print("source")
    return b"xy"


def lower() -> int:
    print("lower")
    return 0


def upper() -> int:
    print("upper")
    return 2


def main() -> int:
    first = bytearray(b"abcdef")
    alias = first
    first[:2] = memoryview(b"xy")
    print(len(alias), alias[0], alias[1], alias[2])
    second = bytearray(b"abcdef")
    second[lower() : upper()] = memoryview(source())
    print(len(second), second[0], second[1], second[2])
    empty = bytearray(b"a")
    empty[:] = memoryview(b"")
    print(len(empty))
    return 0


print(main())
