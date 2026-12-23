def main() -> None:
    acc = 0
    for _r in range(2000):
        xs = "255,128".split(",")
        n = int(xs[0])
        if n.bit_count() == 8:
            acc += n.bit_length()
        f = float(n)
        if f.is_integer():
            acc += len(xs)
        m = 7
        acc += m.bit_count() + m.bit_length()
    print(acc)


main()
