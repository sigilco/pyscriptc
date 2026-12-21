def build() -> int:
    xs: list[list[int]] = []
    xs.append([1, 10])
    xs.insert(0, [2, 20])
    xs.insert(1, [3, 30])
    total = 0
    for row in xs:
        total = total + row[0]
    ys = xs.pop()
    total = total + ys[1]
    zs = xs.pop(0)
    total = total + zs[1]
    return total + len(xs)


print(build())
