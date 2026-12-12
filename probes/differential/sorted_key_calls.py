"""sorted with a key lambda whose body calls a builtin.

The key machinery lowers its generated loop twice for one call, and the
loop variable used to be the lambda's own parameter name: the second
pass saw the first pass's variable in locals as a declaration no valid
value ever reached, emitted a save/restore around the key loop, and the
copy read uninitialized memory - the binary died in the runtime string
scan (issue #1729). The loop variable is a fresh temporary now. These
spells byte-match CPython, including a pre-existing local of the
parameter's name, which the lambda never clobbers in either runtime.
"""

from collections.abc import Callable


def by_length() -> int:
    xs: list[str] = ["ccc", "a", "bb"]
    ys = sorted(xs, key=lambda x: len(x))
    for y in ys:
        print(y)
    return 0


def scoped() -> int:
    xs: list[str] = ["bb", "a"]
    x = "pre"
    ys = sorted(xs, key=lambda x: len(x))
    for y in ys:
        print(y)
    print(x)
    return 0


def run() -> int:
    by_length()
    scoped()
    ns: list[int] = [3, 1, 2]
    for n in sorted(ns, key=lambda v: 0 - v):
        print(n)
    empty: list[str] = []
    print(len(sorted(empty, key=lambda z: len(z))))
    return 0


run()


def builtin_keys() -> int:
    ns: list[int] = [3, -1, 2, -4]
    for n in sorted(ns, key=abs):
        print(n)
    xs: list[str] = ["bb", "a", "ccc"]
    for x in sorted(xs, key=len, reverse=True):
        print(x)
    return 0


builtin_keys()


def variable_keys() -> int:
    """A key held in a variable calls through the cell (issue #1755)."""

    def first(s: str) -> str:
        return s[0]

    words: list[str] = ["bb", "aa", "dd", "cc", "ab", "ba"]
    for w in sorted(words, key=first):
        print(w)
    for w in sorted(words, key=first, reverse=True):
        print(w)

    def neg(x: int) -> int:
        return -x

    for n in sorted([3, 1, 2], key=neg):
        print(n)
    return 0


variable_keys()


def boundary_key(rows: list[str], keyfn: Callable[[str], str]) -> list[str]:
    return sorted(rows, key=keyfn)


def query_builder_shape() -> int:
    """The key crosses a function boundary, the fluent order_by shape."""

    def lower_first(s: str) -> str:
        return s.lower()

    for w in boundary_key(["Pear", "apple", "Avocado"], lower_first):
        print(w)
    return 0


query_builder_shape()
