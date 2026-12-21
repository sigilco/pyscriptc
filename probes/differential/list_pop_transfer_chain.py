def build() -> int:
    xs: list[list[int]] = [[1], [2]]
    ys: list[list[int]] = []
    ys.append(xs.pop())
    ys.insert(0, xs.pop())
    return ys[0][0] + ys[1][0] + len(xs)


print(build())
