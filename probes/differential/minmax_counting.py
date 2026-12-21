def main() -> None:
    acc = 0
    for _rnd in range(2000):
        xs: list[int] = [3, 1, 2]
        acc += min(xs) + max(xs)
    print(acc)


main()
