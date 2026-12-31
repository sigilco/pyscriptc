def probe_main() -> None:
    d = {}
    print(len(d))
    d = {"a": 1, "b": 2}
    print(len(d), d["a"])
    xs = []
    print(len(xs))
    xs = [4, 5, 6]
    print(len(xs), xs[1])
    s = set()
    print(len(s))
    s = {4, 5}
    print(len(s), 4 in s)


probe_main()
