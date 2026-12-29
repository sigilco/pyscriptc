def main() -> None:
    ints: list[int] = []
    for i in range(40):
        ints.append(i)
    print(10 in ints)
    ints[10] = 99
    ints[-1] = 1234
    ints.append(555)
    print(10 in ints)
    print(99 in ints)
    print(555 in ints)
    print(ints[10] + ints[-1] + len(ints))

    floats: list[float] = [1.5, 2.5]
    floats[-1] = 4.5
    print(floats[0] + floats[-1])

    pushed_floats: list[float] = []
    pushed_floats.append(1.5)
    pushed_floats.append(2.5)
    print(pushed_floats[0] + pushed_floats[-1])

    bools: list[bool] = [True, False]
    bools[1] = True
    print(bools[0] and bools[-1])

    pushed_bools: list[bool] = []
    pushed_bools.append(True)
    pushed_bools.append(False)
    print(pushed_bools[0] and not pushed_bools[-1])


main()
