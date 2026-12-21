def main() -> None:
    acc = 0
    xs: list[int] = [1, 2, 3, 5, 8]
    for v in [2, 4, 8]:
        if v in xs:
            acc += v
        if v not in xs:
            acc -= v
    ys: list[str] = ["alpha", "beta"]
    for w in ["alpha", "gamma"]:
        if w in ys:
            acc += len(w)
    zs: list[float] = [1.5, 2.5]
    if 2.5 in zs:
        acc += 100
    seen: set[int] = set()
    for j in range(5):
        seen.add(j)
    for probe in [3, 9]:
        if probe in seen:
            acc += probe
        if probe not in seen:
            acc += 1000
    words: set[str] = set()
    words.add("x")
    if "x" in words:
        acc += 7
    print(acc)


main()
