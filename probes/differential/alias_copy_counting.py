def main() -> None:
    n = 0
    for _i in range(50):
        tmp = [3, 1, 2]
        ys = tmp
        n += ys[0]
        n += len(tmp)
    for _j in range(50):
        xs = [3, 1, 2]
        ys2 = sorted(xs)
        tmp2 = ys2
        n += tmp2[2]
    print(n)


main()
