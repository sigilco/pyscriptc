# SPDX-License-Identifier: Apache-2.0
"""re.fullmatch backtracks until a match reaches the end of the text."""

import re


def show(p: str, s: str) -> None:
    m = re.fullmatch(p, s)
    if m is None:
        print(p, s, "none")
    else:
        print(p, s, m.start(), m.end(), m.group())


def main() -> None:
    for p in [r"a|ab", r"a*?", r"(a|ab)(c|bcd)", r"(?=a)a|ab", r"\w+?", r"a|b"]:
        for s in ["", "a", "ab", "aaa", "abcd", "ab\n", "ñé"]:
            show(p, s)
    m = re.fullmatch(r"(a|ab)(c|bcd)?", "abcd")
    if m is not None:
        print(m.group(1), m.group(2))


main()
