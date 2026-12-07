import sys
# ruff: noqa: UP031 - the percent spelling is one of the constructs under test


def run() -> int:
    xs: list[int] = [1, 2, 3]
    print(str(xs))
    print(repr(xs))
    print(f"got {xs}")
    d: dict[str, int] = {"a": 1}
    print(str(d))
    print(f"{d}")
    ss: list[str] = ["x", "it's", 'q"q', "back\\slash"]
    print(repr(ss))
    print(str(ss))
    fs: list[float] = [1.5, 2.0, -0.5]
    print(repr(fs))
    bs: list[bytes] = [b"ab", b""]
    print(repr(bs))
    empty: list[int] = []
    print(repr(empty))
    di: dict[int, str] = {1: "one", 2: "two"}
    print(repr(di))
    print("%s %r" % (xs, d))
    print(xs)
    print(d)
    uni: list[str] = ["héllo", "☃"]
    print(repr(uni))
    print(f"{uni!r}")
    return 0


sys.exit(run())
