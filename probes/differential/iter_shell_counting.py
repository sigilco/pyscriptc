def main() -> None:
    total = 0
    for _r in range(20000):
        xs = [1, 2, 3]
        it = iter(xs)
        total += next(it, 0)
    print(total)


main()
