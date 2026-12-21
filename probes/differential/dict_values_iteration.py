def walk(d: dict[str, int]) -> int:
    acc = 0
    for v in d.values():
        acc += v
    return acc


def main() -> None:
    acc = 0
    for _rnd in range(2000):
        d: dict[str, int] = {}
        d["a"] = 1
        d["bb"] = 2
        acc += walk(d)
    print(acc)


main()
