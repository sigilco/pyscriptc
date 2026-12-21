def walk(d: dict[str, int]) -> int:
    acc = 0
    for k in d:
        acc += len(k)
    return acc


def main() -> None:
    acc = 0
    for _rnd in range(2000):
        d: dict[str, int] = {}
        d["a"] = 1
        d["bb"] = 2
        acc += walk(d)
        total = 0
        for key in d:
            total += d[key]
        acc += total
    print(acc)


main()
