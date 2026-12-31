def runtime_digits() -> int:
    print("digits")
    return -2


def main() -> int:
    print(repr(round(123.4, -1)))
    print(repr(round(125.0, -2)))
    print(repr(round(150.0, -2)))
    print(repr(round(250.0, -2)))
    print(repr(round(350.0, -2)))
    print(repr(round(500.0, -3)))
    print(repr(round(1500.0, -3)))
    print(repr(round(-123.4, -3)))
    print(repr(round(999.0, runtime_digits())))
    print(repr(round(0.999, 1)))
    print(repr(round(0.05, 1)))
    print(repr(round(2.675, 2)))
    print(repr(round(1.4e-315, 315)))
    print(repr(round(1e-320, 324)))
    print(repr(round(123.456, 324)))
    print(repr(round(1e300, 400)))
    print(repr(round(123.4, -400)))
    print(repr(round(123.4, -401)))
    print(repr(round(-123.4, -400)))
    print(repr(round(5e-324, -324)))
    print(repr(round(-5e-324, -324)))
    print(repr(round(1e307, -308)))
    print(repr(round(5e307, -308)))
    print(repr(round(9.99e307, -308)))
    print(repr(round(1e308, -309)))
    print(repr(round(-1e308, -309)))
    print(repr(round(float("inf"), -1)))
    print(repr(round(float("-inf"), 2)))
    print(repr(round(float("nan"), 324)))
    return 0


print(main())
