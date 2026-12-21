def main() -> None:
    acc = 0
    for rnd in range(2000):
        xs: list[int] = [1, 2, 3]
        ys = xs[:]
        acc += len(ys)
    print(acc)
main()
