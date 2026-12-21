def add_row(xs: list[list[int]], row: list[int]) -> None:
    xs.append(row)


def identity(row: list[int]) -> list[int]:
    return row


def main() -> None:
    acc = 0
    for rnd in range(300):
        xs: list[list[int]] = []
        for j in range(10):
            row: list[int] = [j, rnd]
            add_row(xs, row)
        for inner in xs:
            acc += len(inner) + inner[0]
    echoed = identity([1, 2, 3])
    acc += len(echoed)
    print(acc)


main()
