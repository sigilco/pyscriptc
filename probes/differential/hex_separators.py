def sep() -> str:
    print("sep")
    return ":"


def count() -> int:
    print("count")
    return -2


def main() -> int:
    print(b"abcdef".hex())
    print(b"abcdef".hex(":"))
    print(b"abcdef".hex(":", 0))
    print(b"abcdef".hex(":", 2))
    print(b"abcdefg".hex(":", 2))
    print(b"abcdefg".hex(":", -2))
    print(b"abcdef".hex(b"$", -2))
    print(b"abc".hex(":", 4))
    print(b"abc".hex(":", -4))
    print(repr(b"abc".hex("\x00")))
    print(repr(b"abc".hex(b"\x7f")))
    print(b"abcdefg".hex(sep(), count()))
    raw = bytearray(b"abcdefg")
    digest = raw.hex(":", 2)
    raw[0] = 0
    print(digest, raw.hex())
    print(memoryview(b"abcdefg").hex(":", 2))
    view_raw = bytearray(b"abcdefg")
    view_digest = memoryview(view_raw).hex(b"*", -2)
    view_raw[0] = 0
    print(view_digest, view_raw.hex())
    print(repr(b"".hex(":", 2)))
    print(repr(bytearray().hex(":")))
    return 0


print(main())
