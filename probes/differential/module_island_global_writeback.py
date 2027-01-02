"""Island-mutated scalar module globals write back into native slots (issue #2901)."""

count: int = 7
ratio: float = 1.5
name: str = "ab"
flag: bool = False


def leak() -> None:
    global count
    count = count * 999983


def scale() -> None:
    global ratio
    ratio = ratio * 2.0


def grow() -> None:
    global name
    name = name * 3


def flip() -> None:
    global flag
    flag = not flag


def main() -> None:
    leak()
    scale()
    grow()
    flip()
    print(count)
    print(ratio)
    print(name)
    print(flag)


main()
