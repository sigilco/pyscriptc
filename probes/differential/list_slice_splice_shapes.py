def run() -> int:
    xs: list[int] = [1, 2, 3, 4, 5]
    xs[1:3] = [8, 9]
    print(xs)
    xs[1:3] = [7, 8, 9, 10]
    print(xs)
    xs[0:2] = [0]
    print(xs)
    xs[2:2] = [100, 101]
    print(xs)
    ys: list[int] = [1, 2, 3]
    ys[0:3] = ys
    print(ys)
    empty: list[int] = [5]
    xs[1:4] = empty[0:0]
    print(xs)
    big: list[int] = [0] * 100
    for i in range(100):
        big[i] = i
    big[40:60] = [9] * 20
    print(big[39], big[40], big[59], big[60], len(big))
    big[90:100] = [1, 2]
    print(len(big), big[89], big[90], big[91])
    return 0
