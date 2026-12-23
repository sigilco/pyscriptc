def main() -> None:
    acc = 0
    for _r in range(2000):
        parts = "pre-mid-post".split("-")
        s = parts[0] + "-Body"
        m = parts[1]
        t = s.casefold()
        if t.isascii():
            acc += len(t)
        u = s.removeprefix("pre")
        v = u.removesuffix("body")
        acc += len(v)
        w = m.zfill(8)
        acc += len(w)
        x = m.expandtabs(4)
        acc += len(x)
        a = m.ljust(9)
        b = m.rjust(9, "*")
        c = m.center(11, "-")
        acc += len(a) + len(b) + len(c)
        q = parts[0] + "xx"
        acc += len(q.strip("x")) + len(q.lstrip("x")) + len(q.rstrip("x"))
    print(acc)


main()
