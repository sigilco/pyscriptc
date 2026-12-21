def build(n: int) -> list:
    xs: list[list[int]] = []
    for j in range(n):
        row: list[int] = [j]
        xs.append(row)
    return xs


def main() -> None:
    total = 0
    for _rnd in range(200):
        ys = build(6)
        total += len(ys) + ys[0][0] + ys[5][0]
    print(total)


main()
