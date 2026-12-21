def main() -> None:
    acc = 0
    for _r in range(2000):
        d: dict[str, int] = {"a": 1, "b": 2}
        del d["a"]
        acc += len(d) + d["b"]
        d2: dict[str, str] = {}
        d2["k"] = "v"
        del d2["k"]
        acc += len(d2)
        acc += d.pop("b", 0)
    print(acc)


main()
