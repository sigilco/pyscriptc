"""list(xs) of a list is the copy: the result mutates independently of the
source, list(d) yields the keys in insertion order, and the conversion of a
nested list copies the shell (not the rows)."""


def main() -> None:
    xs = [1, 2, 3]
    ys = list(xs)
    ys.append(4)
    print(xs, ys)

    ss = ["a", "b"]
    tt = list(ss)
    tt.append("c")
    print(ss, tt)

    fs = [1.5, 2.5]
    gs = list(fs)
    print(gs)

    d = {"k": 1, "j": 2}
    print(list(d))

    rows = [[1], [2]]
    rr = list(rows)
    rr.append([3])
    print(len(rows), len(rr))
    print(rr[0], rr[1])

    n = 0
    for _i in range(50):
        tmp = list(xs)
        n += len(tmp)
    print(n)


main()
