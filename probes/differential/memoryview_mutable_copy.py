def source() -> bytearray:
    print("source")
    return bytearray(b"xyz")


def main() -> int:
    source_value = bytearray(b"abc")
    frozen = bytes(memoryview(source_value))
    copied = bytearray(memoryview(source_value))
    made_frozen = bytes(memoryview(source()))
    made_copy = bytearray(memoryview(source()))
    empty = bytearray()
    empty_frozen = bytes(memoryview(empty))
    empty_copy = bytearray(memoryview(empty))
    empty_two = bytearray()
    empty_frozen_two = bytes(memoryview(empty_two))
    source_value[0] = 88
    print(repr(frozen), copied.decode())
    print(repr(made_frozen), made_copy.decode())
    print(
        source_value.decode(),
        len(empty_frozen),
        len(empty_copy),
        empty_frozen is empty_frozen_two,
        bytes(empty) is bytes(empty_two),
    )
    return 0


print(main())
