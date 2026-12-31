"""Explicit-base int parsing of Unicode decimal digits."""


def probe() -> None:
    print(int("١٢٣", 10))
    print(int("١٢٣", 16))
    print(int("+١_٢", 10))
    print(int(" ١٢ ", 10))
    print(int("0x١", 16))
    print(int("0b١", 2))
    print(int("०١٢३४५६७८९", 10))
    print(int("١٢٣", 0))
    print(int("+١_٢", 0))
    print(int("0x١", 0))
    print(int("0b١", 0))
    print(int(b"123", 10))
    print(int(b"\t123\r\n", 10))
    for text, base in (("٢", 2), ("١_", 10), ("_١", 10), ("0١", 0), ("0_١", 0)):
        try:
            print(int(text, base))
            print("raise-miss")
        except ValueError:
            print("raise-hit")
    for value in (b"\xd9\xa1", b"\xc2\xa0123", b"1x"):
        try:
            print(int(value, 10))
            print("bytes-raise-miss")
        except ValueError as e:
            print(str(e))
