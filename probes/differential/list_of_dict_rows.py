def main() -> None:
    acc = 0
    for _rnd in range(2000):
        rows: list[dict[str, str]] = []
        row: dict[str, str] = {}
        row["name"] = "x"
        row["city"] = "y"
        rows.append(row)
        for entry in rows:
            for key in entry:
                acc += len(key)
    print(acc)


main()
