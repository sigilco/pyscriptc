def main() -> None:
    acc = 0
    for _rnd in range(2000):
        parts: list[str] = []
        parts.append("a")
        parts.append("b")
        s = ",".join(parts)
        acc += len(s) + len(parts)
    print(acc)


main()
