def leaf(row: list[int]) -> int:
    return row[0] + len(row)


def mid(row: list[int]) -> int:
    return leaf(row) + 1


def top(row: list[int]) -> int:
    return mid(row) * 2


def main() -> None:
    acc = 0
    for rnd in range(300):
        row: list[int] = [rnd, rnd + 1]
        acc += top(row)
    print(acc)


main()
