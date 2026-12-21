def main() -> None:
    acc = 0
    for _rnd in range(2000):
        xs: list[int] = [1, 2, 3]
        v = xs.pop(0)
        acc += v + len(xs)
    print(acc)


main()
