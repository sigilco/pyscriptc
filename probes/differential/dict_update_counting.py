def main() -> None:
    acc = 0
    for _r in range(2000):
        d: dict[str, int] = {"a": 1}
        d.update({"c": 3, "d": 4})
        acc += len(d) + d["c"]
        e: dict[str, str] = {}
        e.update({"k": "v"})
        acc += len(e)
    print(acc)


main()
