def main() -> None:
    acc = 0
    for _r in range(2000):
        u = "abc".upper()
        acc += len(u)
        lo = u.lower()
        acc += len(lo)
        t = "  ab  ".strip()
        acc += len(t)
        if u.startswith("AB") and lo.endswith("c"):
            acc += 1
    print(acc)


main()
