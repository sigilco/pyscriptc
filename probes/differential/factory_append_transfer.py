def make_row(j: int, rnd: int) -> list[int]:
    row: list[int] = [j, rnd]
    return row


def main() -> None:
    acc = 0
    for rnd in range(2000):
        xs: list[list[int]] = []
        for j in range(10):
            row = make_row(j, rnd)
            xs.append(row)
        for inner in xs:
            acc += len(inner) + inner[0]
    print(acc)


main()
