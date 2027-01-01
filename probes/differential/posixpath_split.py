import os


def main() -> int:
    print(os.path.split("/usr/local/bin/python3"))
    print(os.path.split("plain"))
    print(os.path.split("/"))
    print(os.path.split("trailing/"))
    print(os.path.splitext("/tmp/archive.tar.gz"))
    print(os.path.splitext(".hidden"))
    print(os.path.splitext("noext"))
    print(os.path.splitext("/a.b/c"))
    print(os.path.splitdrive("/a/b"))
    head, tail = os.path.split("/x/y/z.txt")
    print(head, tail)
    stem, ext = os.path.splitext("name.txt")
    print(stem, ext)
    print(os.path.splitext("/a/b.txt")[1])
    print(os.path.splitdrive("/a/b")[1] == "/a/b")
    print(len(os.path.split("/a/b.txt")))
    print(len((1, 2, 3)))
    return 0


main()
