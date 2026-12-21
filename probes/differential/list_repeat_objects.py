def build() -> int:
    xs: list[list[int]] = [[1], [2]]
    ys = xs * 3
    xs = [[9]]
    total = 0
    for row in ys:
        total = total + row[0]
    return total + xs[0][0] + len(ys)


print(build())
