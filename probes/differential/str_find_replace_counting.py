def main() -> None:
    acc = 0
    for _r in range(2000):
        s = "abcabc"
        acc += s.find("bc")
        acc += s.rfind("c")
        r = s.replace("ab", "xy")
        acc += len(r)
        if r.startswith("xy"):
            acc += 1
    print(acc)


main()
