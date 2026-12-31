def source() -> bytes:
    print("source")
    return b"abc"


def main() -> int:
    print(bytearray(memoryview(b"abc")).decode())
    print(bytearray(memoryview(source())).decode())
    print(len(bytearray(memoryview(b""))))
    return 0


print(main())
