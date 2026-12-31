def source() -> bytes:
    print("source")
    return b"  +1_234\t"


def main() -> int:
    print(int(memoryview(b"12")))
    print(int(memoryview(source())))
    print(int(memoryview(b" -5 ")))
    return 0


print(main())
