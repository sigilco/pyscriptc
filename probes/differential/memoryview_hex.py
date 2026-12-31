def payload() -> bytes:
    print("payload")
    return b"\x1a\x2b\x30"


def main() -> int:
    print(memoryview(b"\x1a\x2b\x30").hex())
    print(memoryview(payload()).hex())
    raw = bytearray(b"\x00\xffabc")
    digest = memoryview(raw).hex()
    raw[0] = 65
    print(digest, raw.hex())
    print(repr(memoryview(bytearray()).hex()))
    print(repr(memoryview(b"").hex()))
    return 0


print(main())
