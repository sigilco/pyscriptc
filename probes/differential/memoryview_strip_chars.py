def chars() -> bytes:
    print("chars")
    return b"ac"


def main() -> int:
    print(repr(b"abc".strip(memoryview(b"ac"))))
    print(repr(b"abc".lstrip(memoryview(b"ac"))))
    print(repr(b"abc".rstrip(memoryview(b"ac"))))
    print(repr(b"cacabcac".strip(memoryview(chars()))))
    print(repr(b"abc".strip(memoryview(b""))))
    return 0


print(main())
