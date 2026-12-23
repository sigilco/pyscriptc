def algebra() -> int:
    a: set[int] = {1, 2, 3}
    b: set[int] = {3, 4}
    u: set[int] = a | b
    if len(u) != 4:
        return 1
    i: set[int] = a & b
    if len(i) != 1 or 3 not in i:
        return 2
    d: set[int] = a - b
    if len(d) != 2 or 3 in d:
        return 3
    x: set[int] = a ^ b
    if len(x) != 3 or 3 in x:
        return 4
    s: set[str] = {"a", "b"}
    t: set[str] = {"b", "c"}
    if len(s | t) != 3 or len(s & t) != 1:
        return 5
    if len(s - t) != 1 or "b" in s - t:
        return 6
    return 0


print(algebra())
