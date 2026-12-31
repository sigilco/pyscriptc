def text() -> str:
    print("text")
    return "0"


def base() -> float:
    print("base")
    return 5.5


def flag() -> bool:
    print("flag")
    return True


def left() -> float:
    print("left")
    return 5.5


def right() -> float:
    print("right")
    return 6.5


def main() -> int:
    try:
        int(text(), base())
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", 5.0)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", base="x")
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", None)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    xs: list[int] = []
    try:
        int("0", xs)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    d: dict[str, int] = {}
    try:
        int("0", d)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", bytearray(b"0"))
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", b"10")
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int(text(), left() if flag() else right())
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    return 0


print(main())
