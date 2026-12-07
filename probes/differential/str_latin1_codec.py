"""str.encode and bytes.decode over latin-1: round trips, boundary code points and the strict raise."""


def run() -> None:
    s: str = "héllo wörld²"
    b: bytes = s.encode("latin-1")
    print(len(b))
    print(b.decode("latin-1"))
    print(b.decode("latin1"))
    print("ascii".encode("latin-1").decode("latin-1"))
    print("ÿ".encode("latin-1").decode("latin-1"))
    print("Ā".encode("utf-8").decode("utf-8"))
    t: str = "abcšdef"
    try:
        t.encode("latin-1")
    except UnicodeEncodeError as e:
        print(e)
