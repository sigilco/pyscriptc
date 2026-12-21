def main() -> None:
    acc = 0
    for _r in range(2000):
        t = "hello world".title()
        acc += len(t)
        c = "abc".capitalize()
        acc += len(c)
        s = "aBc".swapcase()
        acc += len(s)
    print(acc)


main()
