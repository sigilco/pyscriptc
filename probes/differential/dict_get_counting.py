def main() -> None:
    acc = 0
    for _rnd in range(2000):
        counts: dict[str, int] = {}
        for w in ["a", "b", "a"]:
            counts[w] = counts.get(w, 0) + 1
        acc += counts["a"]
    print(acc)


main()
