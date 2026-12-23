def main() -> None:
    acc = 0
    for _rnd in range(2000):
        d = {1: 10, 2: 20, 3: 30}
        del d[1]
        del d[2]
        acc += len(d)
        acc += d[3]
    print(acc)


main()
