def build() -> int:
    xs: list[list[int]] = [[1]]
    xs.insert(-1, [2])
    xs.insert(99, [3])
    ys = xs.pop(-1)
    return xs[0][0] + xs[1][0] + ys[0] + len(xs)


print(build())
