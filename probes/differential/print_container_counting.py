def main() -> None:
    acc = 0
    for _r in range(2000):
        xs: list[int] = [1, 2, 3]
        print(xs)
        ys: dict[str, int] = {"a": 1}
        print(ys)
        acc += len(xs) + len(ys)
    print(acc)


main()
