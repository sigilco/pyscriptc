def source() -> bytes:
    print("source")
    return b"1234"


def lower() -> int:
    print("lower")
    return 1


def upper() -> int:
    print("upper")
    return 3


def main() -> int:
    print(repr(int(memoryview(b"123")[1:3])))
    print(repr(int(memoryview(b"123\x00")[1:3])))
    print(repr(int(memoryview(b"123 ")[1:3])))
    print(repr(int(memoryview(b"123A")[1:3])))
    print(repr(int(memoryview(b"1234")[1:3])))
    print(int(memoryview(source())[lower() : upper()]))
    return 0


print(main())
