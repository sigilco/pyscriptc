def main() -> None:
    acc = 0
    for _r in range(2000):
        if "123".isdigit():
            acc += 1
        if "abc".isalpha():
            acc += 2
        if "ab1".isalnum():
            acc += 4
        if " ".isspace():
            acc += 8
        if "AB".isupper():
            acc += 16
        if "ab".islower():
            acc += 32
        if "12".isdecimal() and "12".isnumeric():
            acc += 64
    print(acc)


main()
