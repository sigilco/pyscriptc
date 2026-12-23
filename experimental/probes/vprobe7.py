def first(xs: list[int]) -> int:
    requires(len(xs) > 0)
    v: int = xs[0]
    assert v == xs[0]
    return v

def appendlen(xs: list[int], n: int) -> int:
    before: int = len(xs)
    xs.append(n)
    after: int = len(xs)
    assert after == before + 1
    return after

def badindex(xs: list[int], i: int) -> int:
    v: int = xs[i]
    assert v >= 0 or v < 0
    return v

def aliased(xs: list[int]) -> int:
    ys: list[int] = xs
    ys.append(1)
    n: int = len(xs)
    assert n >= 1
    return n

def buildit(n: int) -> int:
    xs: list[int] = [1, 2]
    xs.append(n)
    v: int = xs[2]
    assert v == n
    return v
