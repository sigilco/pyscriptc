def main() -> None:
    ints: list[int] = [10, 20, 30]
    floats: list[float] = [1.5, 2.5]
    bools: list[bool] = [True, False]
    total = ints[0] + ints[-1] + int(floats[-2] * 2.0)
    if bools[0] and not bools[-1]:
        total += 1
    print(total)
    ints[1] = 9
    print(ints[1] + ints[-2])


main()
