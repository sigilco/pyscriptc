def main() -> None:
    acc = 0
    for _rnd in range(2000):
        xs = list()
        xs.append(1)
        xs.append(2)
        acc += len(xs)
        d = dict()
        for k in [1, 2]:
            d[k] = k * 2
        acc += len(d)
        seen = set()
        for x in [1, 2, 2]:
            seen.add(x)
        acc += len(seen)
    print(acc)


main()
