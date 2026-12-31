def separator() -> bytes:
    print("sep")
    return b" "


def maximum() -> int:
    print("cap")
    return 1


def main() -> int:
    print(repr(b"a b".split(memoryview(b" "))))
    print(repr(b"a b".rsplit(memoryview(b" "))))
    print(repr(b"a b c".split(memoryview(separator()), maximum())))
    print(repr(b"a b c".rsplit(memoryview(b" "), 1)))
    print(repr(b"a b".split(sep=memoryview(b" "))))
    return 0


print(main())
