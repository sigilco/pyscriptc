def sep() -> str:
    print("sep")
    return ":"


def count() -> int:
    print("count")
    return -2


def source() -> bytes:
    print("source")
    return b"abcdefg"


def main() -> int:
    print(b"abcdefg".hex(sep=":"))
    print(b"abcdefg".hex(sep="*", bytes_per_sep=2))
    print(b"abcdefg".hex(bytes_per_sep=-2, sep="*"))
    print(b"abcdefg".hex(sep=sep(), bytes_per_sep=count()))
    print(b"abcdefg".hex("*", bytes_per_sep=count()))
    print(bytearray(b"abcdefg").hex(bytes_per_sep=count(), sep=sep()))
    print(b"abcdefg".hex(bytes_per_sep=count()))
    print(bytearray(b"abcdefg").hex(bytes_per_sep=2))
    print(bytearray(b"abcdefg").hex(bytes_per_sep=count()))
    print(memoryview(b"abcdefg").hex(bytes_per_sep=count(), sep=sep()))
    print(source().hex(bytes_per_sep=count(), sep=sep()))
    print(memoryview(source()).hex(bytes_per_sep=count(), sep=sep()))
    sep_text = ":"

    def rebind_count() -> int:
        nonlocal sep_text
        print("rebind-count")
        sep_text = "*"
        return -2

    print(b"abcdefg".hex(sep=sep_text, bytes_per_sep=rebind_count()))
    raw = bytearray(b"abcdefg")
    digest = raw.hex(sep=b"$", bytes_per_sep=-2)
    raw[0] = 0
    print(digest, raw.hex())
    print(repr(b"abc".hex(sep="\x00")))
    print(repr(bytearray(b"abc").hex(sep=b"\x7f")))
    return 0


print(main())
