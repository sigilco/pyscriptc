from collections.abc import Iterator


def main() -> int:
    ba = bytearray([97, 98, 99])
    it: Iterator[int] = iter(ba)
    print(next(it))
    ba.clear()
    print(list(it))
    print(next(it, 7))

    bb = bytearray([1, 2, 3])
    live: Iterator[int] = iter(bb)
    print(next(live))
    bb.append(4)
    print(list(live))

    total = 0
    for byte in bytearray([5, 6]):
        total += byte
    print(total)

    drain: Iterator[int] = iter(bytearray([8, 9]))
    for byte in drain:
        print(byte)
    print(list(drain))

    mixed: Iterator[int] = iter(bytearray([20, 21]))
    print(next(mixed))
    mixed = iter([30, 31])
    print(next(mixed))
    print(list(mixed))
    return 0


print(main())
