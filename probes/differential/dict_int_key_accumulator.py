def main() -> None:
    acc = 0
    for _rnd in range(2000):
        d = {}
        for i in range(4):
            d[i] = i * 2
        acc += d[3]
        counts = {}
        for w in ["a", "b", "a"]:
            counts[w] = counts.get(w, 0) + 1
        acc += counts["a"]
    print(acc)


main()
