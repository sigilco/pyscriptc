def main() -> None:
    acc = 0
    for _r in range(2000):
        xs: list[int] = [1, 2, 3]
        xs.insert(0, 9)
        xs.insert(2, 7)
        xs.remove(2)
        acc += len(xs) + xs[0]
    print(acc)


main()
