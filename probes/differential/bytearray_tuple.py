def make() -> tuple[int, int]:
    print("evaluated")
    return (68, 69)


def main() -> int:
    fixed: tuple[int, int, int] = (70, 71, 72)
    print(bytearray(fixed).decode())
    print(bytearray(make()).decode())
    print(bytearray((65, 66, 67)).decode(), len(bytearray((104, 105))))
    try:
        bytearray((256,))
        print("no raise")
    except ValueError:
        print("range-raised")
    return 0


print(main())
