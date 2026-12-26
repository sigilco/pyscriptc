# SPDX-License-Identifier: Apache-2.0
"""re scans after an empty match, the CPython 3.7+ rule.

An empty match is reported once per position, a non-empty match may
still start where an empty one ended, and split keeps the tail once.
"""

import re


def show(label: str, parts: list[str]) -> None:
    print(label, len(parts), "|".join(parts))


def scans(p: str, s: str) -> None:
    show("findall", re.findall(p, s))
    show("split", re.split(p, s))
    print("sub", re.sub(p, "-", s))
    for m in re.finditer(p, s):
        print("finditer", m.start(), m.end(), m.group())


def main() -> None:
    for p in [r"|a", r"a*", r"a*?", r"\b", r"\b|\w+", r"(?=b)", r"$", r"^|b", r"x*"]:
        for s in ["", "a", "ab", "baac", "a b", "ñaé"]:
            print("case", p, s)
            scans(p, s)
    print(re.sub(r"a*", "-", "baac", count=2))
    show("maxsplit", re.split(r"x*", "axbc", maxsplit=2))


main()
