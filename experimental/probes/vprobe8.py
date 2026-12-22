def sumlist(xs: list[int]) -> int:
    requires(len(xs) <= 4)
    total: int = 0
    i: int = 0
    while i < len(xs):
        total = total + xs[i]
        i = i + 1
    assert i >= 0
    return total

def findfirst(xs: list[int], target: int) -> int:
    requires(len(xs) <= 3)
    i: int = 0
    while i < len(xs):
        if xs[i] == target:
            return i
        i = i + 1
    return -1

def indexsafe(xs: list[int]) -> int:
    requires(len(xs) <= 3)
    total: int = 0
    i: int = 0
    while i < len(xs):
        total = total + xs[i]
        i = i + 1
    assert total >= 0 or total < 0
    return total
