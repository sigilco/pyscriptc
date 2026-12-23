def main() -> None:
    acc = 0
    for _r in range(2000):
        s = "abcabc"
        acc += s.count("bc")
        acc += s.index("c")
        t = "  ab  ".lstrip()
        acc += len(t)
        u = "  ab  ".rstrip()
        acc += len(u)
    print(acc)


main()
