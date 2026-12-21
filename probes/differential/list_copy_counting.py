def main() -> None:
    acc = 0
    for _r in range(2000):
        xs: list[str] = ["a", "b"]
        ys = xs.copy()
        acc += len(ys)
        zs: list[int] = [1, 2]
        ws = zs.copy()
        acc += len(ws)
    print(acc)


main()
