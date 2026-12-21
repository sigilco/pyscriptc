def main() -> None:
    acc = 0
    for _r in range(2000):
        parts = "a,b".split(",")
        s = parts[0] + "\n" + parts[1] + "\nlast"
        lines = s.splitlines()
        kept = s.splitlines(True)
        acc += len(lines) + len(kept) + len(lines[0])
    print(acc)


main()
