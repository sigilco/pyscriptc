"""Module-level class instances bind once and share identity (#1715).

An annotated or bare constructor assign at module scope lowers once, at
init, into the process global slot. Every read - at module scope or
inside a function body - is the same object: the constructor never
re-runs, and a mutation through one reader is visible to the others.
An annotated scalar call result takes the same slot: the call runs once
at init even though the value itself is immutable.
"""


class Rec:
    name: str
    count: int

    def __init__(self, name: str):
        print("ctor", name)
        self.name = name
        self.count = 0


def make(n: int) -> int:
    print("make", n)
    return n * 2


r: Rec = Rec("abc")
s = Rec("def")
x: int = make(21)


def bump() -> None:
    r.count = r.count + 1


def rename() -> None:
    r.name = "renamed"


def read() -> str:
    return r.name + ":" + str(r.count) + ":" + s.name + ":" + str(x)


def rebind() -> None:
    global s
    s = Rec("rebound")


def run() -> int:
    print(read())
    bump()
    rename()
    print(read())
    print(x)
    rebind()
    print(read())
    return 0


run()
