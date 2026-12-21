def main() -> None:
    acc = 0
    for _rnd in range(2000):
        xs: list[int] = [1]
        xs.extend([2, 3])
        acc += len(xs)
    print(acc)


main()
