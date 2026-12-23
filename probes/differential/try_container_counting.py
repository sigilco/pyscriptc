def use(xs: list[int]) -> int:
    return len(xs)


def main() -> None:
    n = 0
    for _i in range(50):
        xs = [1, 2, 3]
        try:
            n += len(xs)
        except ValueError:
            n += 1
        ys = [4, 5]
        try:
            ys.append(6)
            n += use(ys)
        except KeyError:
            n += 2
        zs = [7]
        try:
            try:
                n += len(zs)
            except KeyError:
                n += 3
        except ValueError:
            n += 4
        ws = [8, 9]
        try:
            n += len(ws)
        finally:
            n += 1
    print(n)


main()
