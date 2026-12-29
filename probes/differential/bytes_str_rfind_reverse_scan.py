def main() -> None:
    print("aaa".rfind("aa"), "aaaa".rfind("aa"), "abc".rfind("x"))
    print("héllo".rfind("l"), "héllo".rfind("é"), "héllo".rfind(""))
    print(b"aaa".rfind(b"aa"), b"aaaa".rfind(b"aa"), b"abc".rfind(b"x"))
    print(b"xababc".rfind(b"ab", 1, 5), b"abab".rindex(b"a", 0, 3))
    print("abcabc".rfind("bc", 0, 4), "abcabc".rindex("c", 0, 4))


main()
