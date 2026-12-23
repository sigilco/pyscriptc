def main() -> None:
    acc = 0
    for _r in range(2000):
        s = "abc" + str(_r % 10)
        if s.startswith("ab"):
            acc += 1
        if s.endswith("3"):
            acc += 2
        if s.startswith("z"):
            acc += 4
        acc += len(s)
    print(acc)


main()
