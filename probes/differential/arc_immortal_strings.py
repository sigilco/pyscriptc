# SPDX-License-Identifier: Apache-2.0
"""Compile-time immortal string bindings: constant reads, literal compares and
ordinary rebound strings keep CPython's values while the direct/MIR emitters
elide only provable no-op ARC traffic (issue #2765).
"""


def constant_loop(n: int) -> int:
    version: str = "abcdefghijklmnopqrstuvwxyz"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(version)
        if version == "abcdefghijklmnopqrstuvwxyz":
            total = total + 1
        if "x" != "y":
            total = total + 2
        i = i + 1
    return total


def rebound_loop(n: int) -> int:
    version: str = "abc"
    version = version + "def"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(version)
        i = i + 1
    return total


def branch_loop(flag: bool, n: int) -> int:
    if flag:
        word: str = "one"
    else:
        word = "three"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(word)
        i = i + 1
    return total


print(constant_loop(4))
print(rebound_loop(5))
print(branch_loop(True, 3))
print(branch_loop(False, 2))


def unicode_loop(n: int) -> int:
    word: str = "hé🙂"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(word)
        i = i + 1
    return total


print(unicode_loop(4))


class WordBox:
    word: str

    def __init__(self, word: str) -> None:
        self.word = word


def owning_shapes(n: int) -> int:
    word: str = "abc"
    table: dict[str, str] = {}
    table["key"] = word
    values: list[str] = []
    values.append(word)
    box: WordBox = WordBox(word)
    combined: str = word + "def"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(values[0]) + len(table["key"]) + len(box.word) + len(combined)
        i = i + 1
    return total


print(owning_shapes(3))


def parameter_rebind(word: str, flag: bool, n: int) -> int:
    if flag:
        word = "abc"
    total: int = 0
    i: int = 0
    while i < n:
        total = total + len(word)
        i = i + 1
    return total


print(parameter_rebind("xy", False, 3))
print(parameter_rebind("xy", True, 2))
