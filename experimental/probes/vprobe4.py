def halve(x: int) -> int:
    requires(x >= 0)
    r = x // 2
    assert r <= x
    assert r >= 0
    return r

def halvesum(x: int) -> int:
    r = x // 2 + x % 2
    assert r == x
    return r

def negfloor(x: int) -> int:
    r = x // 3
    assert r * 3 <= x + 3
    return r
