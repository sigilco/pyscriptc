def main() -> None:
    acc = 0
    for rnd in range(20):
        s = "abcdef" + str(rnd)
        acc += ord(s[1])
        if s[1:4] == "bcd":
            acc += 1
        b = b"abcdef"
        acc += b[1]
        if b[1:4] == b"bcd":
            acc += 1
    print(acc)


main()
