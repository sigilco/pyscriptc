def main() -> None:
    acc = 0
    for _rnd in range(2000):
        names: list[str] = ["a", "b"]
        first = sorted(names)[0]
        acc += len(first)
    print(acc)


main()
