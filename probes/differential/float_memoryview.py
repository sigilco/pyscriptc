def source() -> bytes:
    print("source")
    return b"  +1_2.5e2\t"


def main() -> int:
    print(float(memoryview(b"12.3")))
    print(float(memoryview(source())))
    raw = bytearray(b"-1.25e2")
    print(float(memoryview(raw)))
    raw[0] = 43
    print(raw.decode())
    print(float(memoryview(bytearray(b"1_2.3_4"))))
    hit = 0
    try:
        float(memoryview(b"junk"))
    except ValueError:
        hit = 1
    empty_hit = 0
    try:
        float(memoryview(bytearray()))
    except ValueError:
        empty_hit = 1
    print(hit, empty_hit)
    return 0


print(main())
