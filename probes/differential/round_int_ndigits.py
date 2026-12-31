"""Integer round with explicit ndigits uses exact half-even decimal rounding."""


def number() -> int:
    print("number")
    return 1234567


def digits() -> int:
    print("digits")
    return -3


def main() -> int:
    print(round(1234567, -3))
    print(round(123, 0), round(123, 1), round(123, 30))
    print(round(5, -1), round(15, -1), round(25, -1))
    print(round(-5, -1), round(-15, -1), round(-25, -1))
    print(round(150, -2), round(250, -2), round(-150, -2), round(-250, -2))
    print(round(4999999999999999999, -19))
    print(round(5000000000000000000, -19))
    print(round(-5000000000000000000, -19))
    print(round(9223372036854775807, -18))
    print(round(-9223372036854775807 - 1, -18))
    print(round(123, -20), round(123, -100))
    print(round(number(), digits()))
    print(round(ndigits=digits(), number=number()))
    print(round(123, ndigits=digits()))
    return 0


print(main())
