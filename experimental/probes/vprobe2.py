def sum_to(n: int) -> int:
    total = 0
    i = 0
    while i < n:
        total = total + i
        i = i + 1
    assert total >= 0
    return total

def double_positive(x: int) -> int:
    r = x * 2
    assert r > x
    return r

def max2(a: int, b: int) -> int:
    if a > b:
        m = a
    else:
        m = b
    assert m >= a
    assert m >= b
    return m
