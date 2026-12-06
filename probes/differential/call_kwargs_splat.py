# SPDX-License-Identifier: Apache-2.0
"""A live dict splat binds named parameters and `**kwargs` at run time (#1336)."""


def plain(a: int, b: int = 4) -> int:
    return a * 10 + b


def mixed(a: int, *xs: int, c: int = 5, **kw: int) -> int:
    total = a + c
    for x in xs:
        total += x
    for key in kw:
        total = total * 10 + kw[key]
    return total


def keyed(**kw: int) -> str:
    out = ""
    for key in kw:
        out = out + key + str(kw[key]) + ";"
    return out


first: dict[str, int] = {"a": 2, "b": 3}
second: dict[str, int] = {"b": 7}
rest: dict[str, int] = {"c": 8, "x": 9, "y": 1}
words: dict[str, int] = {"left": 4, "right": 6}

print(plain(**first))
print(plain(1, **second))
print(plain(**{"a": 5}, b=6))
print(mixed(1, 2, 3, **rest))
print(keyed(**words))
