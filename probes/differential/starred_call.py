"""A runtime-length list spreads into a static parameter table.

The compiler cannot know the sequence length, but it knows the callee's
signature: the spread evaluates once, a runtime length check answers
TypeError the way CPython's argument binding does, and each covered
parameter reads its element at a static index. The static prefix fills
its own slots first, the elements read the list as it stands at the
call - a mutation before the call is visible - and the evaluation
order is the source order: prefix, spread, keywords.
"""


def g(a: int, b: int, c: int) -> int:
    return a * 100 + b * 10 + c


def scaled(a: int, b: int, *, scale: int) -> int:
    return (a + b) * scale


def first() -> int:
    print("first")
    return 1


def make() -> list[int]:
    print("make")
    return [2, 3]


class Rec:
    total: int

    def __init__(self, a: int, b: int):
        self.total = a + b

    def add(self, x: int, y: int) -> int:
        return self.total + x + y


def run() -> int:
    xs: list[int] = [1, 2, 3]
    print(g(*xs))
    ys: list[int] = [2, 3]
    print(g(1, *ys))
    ys.append(4)
    print(g(*ys))
    zs: list[int] = [5, 6]
    print(scaled(*zs, scale=10))
    print(g(first(), *make()))
    cs: list[int] = [7, 8]
    r: Rec = Rec(*cs)
    print(r.total)
    ms: list[int] = [10, 20]
    print(r.add(*ms))
    return 0


run()


def spread_defaults(a: int, b: int = 10, c: int = 20) -> int:
    return a + b + c


def run_defaults() -> int:
    one: list[int] = [1]
    two: list[int] = [1, 2]
    three: list[int] = [1, 2, 3]
    print(spread_defaults(*one))
    print(spread_defaults(*two))
    print(spread_defaults(*three))
    empty: list[int] = []
    try:
        spread_defaults(*empty)
    except TypeError:
        print("short")
    many: list[int] = [1, 2, 3, 4]
    try:
        spread_defaults(*many)
    except TypeError:
        print("long")
    return 0


run_defaults()


def spread_varargs(a: int, *rest: int) -> int:
    total = a
    for r in rest:
        total += r
    return total


def spread_mixed(a: int, b: int = 100, *rest: int) -> int:
    return a + b + sum(rest)


def run_varargs() -> int:
    one: list[int] = [5]
    two: list[int] = [1, 2]
    four: list[int] = [1, 2, 3, 4]
    print(spread_varargs(*one))
    print(spread_varargs(*four))
    print(spread_mixed(*one))
    print(spread_mixed(*two))
    print(spread_mixed(*four))
    empty: list[int] = []
    try:
        spread_varargs(*empty)
    except TypeError:
        print("short")
    return 0


run_varargs()


def triple(a: int, b: int, c: int) -> int:
    return a * 100 + b * 10 + c


def mixed(name: str, n: int, sep: str = "-") -> str:
    return name + sep + str(n)


def pair() -> tuple[str, int]:
    return ("ab", 3)


def run_tuple_spreads() -> int:
    print(triple(*(1, 2, 3)))
    t: tuple[int, int, int] = (4, 5, 6)
    print(triple(*t))
    print(mixed(*("x", 1)))
    print(mixed(*("x", 1, "+")))
    print(mixed(*pair()))
    return 0


run_tuple_spreads()
