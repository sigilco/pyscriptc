# SPDX-License-Identifier: MIT
# ruff: noqa: B905 - zip(strict=) is outside the lowered zip surface under test.
"""repr() of fixed tuples and printable nested containers."""


def make_pair() -> tuple[int, int]:
    print("make")
    return (1, 2)


def probe_main() -> None:
    print(repr((1,)))
    print(repr((None, "x")))
    print(repr((True, b"x", 1.5)))
    print(repr((("a", 1), ("b", 2))))
    print(repr((["x", "y"], {"k": 3})))
    print(repr([("x", True), ("y", False)]))
    print(repr({"pair": ("a", 1)}))
    print(repr("this is the partition method".partition("ti")))
    print(repr(list(zip(range(2), range(2)))))
    print(repr(make_pair()))


probe_main()
