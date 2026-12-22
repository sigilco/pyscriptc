def main() -> None:
    acc = 0
    for _rnd in range(2000):
        xs = [1, 2, 3, 4]
        del xs[0]
        del xs[1]
        acc += len(xs)
        acc += xs[0]
    print(acc)


main()
