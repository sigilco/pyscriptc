def main() -> None:
    for rnd in range(300):
        xs: list[list[int]] = []
        for j in range(8):
            row: list[int] = [j, rnd]
            xs.append(row)
        total = 0
        for row in xs:
            total += row[0] + row[1]
    print(total)


main()
