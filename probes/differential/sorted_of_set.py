# SPDX-License-Identifier: Apache-2.0
"""sorted() of a set and of dict keys (issue #1621).

sorted accepts any iterable in CPython; the subset materializes the
set's dense element array as the list `list(xs)` spells, so the result
is the typed list either way. The shapes: a plain set, a set
comprehension (the humanizer validate-package shape), reverse, a key
lambda, and dict keys.
"""


def probe() -> list[int]:
    numbers: list[int] = [1, 2, 2]
    return sorted({number for number in numbers if numbers.count(number) > 1})


def main() -> None:
    xs: set[int] = {3, 1, 2}
    print(sorted(xs))
    print(probe())
    ys: set[str] = {"bb", "a", "ccc"}
    print(sorted(ys, reverse=True))
    print(sorted(ys, key=lambda s: len(s)))
    d: dict[str, int] = {"b": 1, "a": 2}
    print(sorted(d.keys()))
    print(sorted(d))


main()
