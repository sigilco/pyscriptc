def main() -> None:
    acc = 0
    for _r in range(2000):
        xs: list[int] = [1, 2, 3, 2]
        acc += xs.index(2)
        acc += xs.count(2)
        acc += xs.count(9)
    print(acc)


main()
