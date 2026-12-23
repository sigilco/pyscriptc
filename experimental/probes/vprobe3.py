def clamp(x: int, lo: int, hi: int) -> int:
    requires(lo <= hi)
    if x < lo:
        r = lo
    elif x > hi:
        r = hi
    else:
        r = x
    assert r >= lo
    assert r <= hi
    return r

def clamp_bad(x: int, lo: int, hi: int) -> int:
    requires(lo <= hi)
    if x < lo:
        r = lo
    else:
        r = x
    assert r <= hi
    return r

def halve_floor(x: int) -> int:
    requires(x >= 0)
    requires(x < 100)
    r = x - x
    assert r == 0
    return r
