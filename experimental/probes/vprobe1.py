def abs_val(x: int) -> int:
    if x < 0:
        r = 0 - x
    else:
        r = x
    assert r >= 0
    return r

def clamp(x: int, lo: int, hi: int) -> int:
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x
