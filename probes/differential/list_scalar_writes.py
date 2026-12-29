def main() -> None:
    ints: list[int] = []
    for i in range(40):
        ints.append(i)
    print(10 in ints)
    ints[10] = 99
    ints[-1] = 1234
    print(10 in ints)
    print(99 in ints)
    print(ints[10] + ints[-1])

    floats: list[float] = [1.5, 2.5]
    floats[-1] = 4.5
    print(floats[0] + floats[-1])

    bools: list[bool] = [True, False]
    bools[1] = True
    print(bools[0] and bools[-1])


main()
