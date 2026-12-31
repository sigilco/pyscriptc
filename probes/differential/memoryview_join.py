def first() -> bytes:
    print("first")
    return b"ab"


def second() -> bytes:
    print("second")
    return b"cd"


def main() -> int:
    print(b".".join([memoryview(b"ab"), b"cd"]))
    print(b".".join([b"ab", memoryview(b"cd")]))
    print(b".".join([memoryview(first()), memoryview(second())]))
    print(repr(b",".join([memoryview(b"")])))
    return 0


print(main())
