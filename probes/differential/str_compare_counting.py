def main() -> None:
    acc = 0
    for _r in range(2000):
        rec: dict[str, str] = {}
        rec["level"] = "ERROR"
        if rec["level"] == "ERROR":
            acc += 1
        a = "x" + str(1)
        b = "x" + str(1)
        if a == b:
            acc += 1
        parts = "k|v".split("|")
        if parts[0] == "k":
            acc += 1
    print(acc)


main()
