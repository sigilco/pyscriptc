"""Forward iteration over a list re-reads the length every step, exactly like
CPython's listiterator: items appended during the loop are visited, shrinking
the list ends iteration early. The cached-length lowering stopped at the
length the list had when the loop started."""


def main() -> None:
    xs = [1, 2]
    out = []
    n = 0
    for x in xs:
        out.append(x)
        n += 1
        if n < 5:
            xs.append(x + 10)
        if n > 20:
            break
    print(out)

    ys = [1, 2, 3, 4, 5]
    seen = []
    for y in ys:
        seen.append(y)
        if y == 2:
            ys.pop()
    print(seen)

    plain = []
    for x in [10, 20, 30]:
        plain.append(x)
    print(plain)


main()
