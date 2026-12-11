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
