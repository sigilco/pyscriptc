def main() -> None:
    acc = 0
    for _rnd in range(2000):
        d = {1: 2, 3: 4}
        d[5] = 6
        acc += len(d)
        e = {x: x * 2 for x in [1, 2, 3]}
        acc += len(e)
    print(acc)


main()
