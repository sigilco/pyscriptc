def measure(xs: list[list[int]]) -> int:
    total = 0
    for inner in xs:
        total += len(inner) + inner[0]
    return total


def main() -> None:
    acc = 0
    for rnd in range(300):
        xs: list[list[int]] = []
        for j in range(10):
            row: list[int] = [j, rnd]
            xs.append(row)
        acc = measure(xs)
    print(acc)


main()
