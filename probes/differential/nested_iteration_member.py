def main() -> None:
    acc = 0
    for _rnd in range(2000):
        xs: list[list[int]] = []
        for j in range(4):
            xs.append([j, j + 1])
        for row in xs:
            for v in row:
                acc += v
    print(acc)


main()
