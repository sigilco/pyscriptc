def probe(a: int, b: int = 5) -> int:
    return a + b


def main() -> None:
    n = 0
    for _i in range(50):
        xs = [3, 1, 2]
        try:
            n += len(xs)
        except IndexError:
            n += 0
    for _j in range(50):
        ys = [3]
        try:
            n += probe(*ys)
        except TypeError:
            n += 0
    for _k in range(50):
        zs = [3, 1, 2]
        try:
            zs.append(4)
            n += len(zs)
        except IndexError:
            n += 0
    for _m in range(50):
        ws = [3, 1, 2]
        try:
            for w in ws:
                n += w
        except IndexError:
            n += 0
    print(n)


main()
