def payload() -> bytes:
    print("payload")
    return b"through a function"


def main() -> int:
    print(repr(str(memoryview(b"character buffers are decoded to unicode"), "utf-8", "strict")))
    print(repr(str(memoryview(payload()), encoding="utf-8")))
    print(repr(str(object=memoryview(bytearray(b"keyword object")), encoding="utf-8", errors="strict")))
    raw = bytearray(b"abc")
    decoded = str(memoryview(raw), "utf-8")
    raw[0] = 120
    print(decoded, raw.decode())
    print(repr(str(memoryview(bytearray()), "utf8")))
    return 0


print(main())
