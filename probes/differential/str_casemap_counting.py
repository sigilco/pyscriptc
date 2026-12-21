def main() -> None:
    acc = 0
    for _r in range(2000):
        u = "abc".upper()
        acc += len(u)
        l = u.lower()
        acc += len(l)
        t = "  ab  ".strip()
        acc += len(t)
        if u.startswith("AB") and l.endswith("c"):
            acc += 1
    print(acc)


main()
