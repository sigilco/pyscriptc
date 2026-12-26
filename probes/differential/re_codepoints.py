# SPDX-License-Identifier: Apache-2.0
"""re over code points: a non-ASCII character is one character.

Classes, '.', '\\b', case folding, quantifiers, look-behind widths,
zero-width advancement and Match offsets all count code points, and
re.ASCII narrows the class escapes and the folding back to ASCII.
"""

import re


def show(label: str, parts: list[str]) -> None:
    print(label, len(parts), "|".join(parts))


def classes(s: str) -> None:
    show("letters", re.findall(r"[^\W\d_]+", s))
    show("words", re.findall(r"\w+", s))
    show("nonwords", re.findall(r"\W", s))
    show("digits", re.findall(r"\d+", s))
    show("spaces", re.split(r"\s+", s))
    show("dot", re.findall(r".", s))
    show("set", re.findall(r"[áñ😀]", s))
    show("range", re.findall(r"[à-ü]+", s))
    show("escaped range", re.findall(r"[\u00e0-\u00fc\U0001f600-\U0001f64f]", s))
    show("hex", re.findall(r"\xf1", s))
    show("negated", re.findall(r"[^a-z ]", s))
    show("ascii words", re.findall(r"\w+", s, flags=re.ASCII))
    show("ascii letters", re.findall(r"(?a)[^\W\d_]+", s))
    show("bounds", re.findall(r"\b\w", s))
    show("ascii bounds", re.findall(r"\b\w", s, flags=re.ASCII))
    for kind, digit, rest in re.findall(r"([^\W\d_]+)|(\d)|(.)", s, flags=re.S):
        print("token", kind, digit, rest)


def folding(s: str) -> None:
    show("literal", re.findall(r"ñ", s, flags=re.I))
    show("class", re.findall(r"[à-ý]+", s, flags=re.I))
    show("ascii", re.findall(r"ñ|a", s, flags=re.I | re.A))
    show("backref", re.split(r"(ñ)\1", s, flags=re.I))


def offsets(s: str) -> None:
    for m in re.finditer(r"(ñ)?(\w)\b", s):
        print(m.start(), m.end(), m.span(1), m.span(2), m.group())
    hit: re.Match | None = re.search(r"(?<=ó)n", s)
    if hit is not None:
        print("behind", hit.span())
    print(len(re.findall(r"x*", s)), re.sub(r"x*", "-", s))
    print(re.sub(r"ó+", "o", s), re.sub(r"(\w)$", r"<\1>", s))


def main() -> None:
    for s in ["instalación 25", "Ángel ñandú", "÷ × ª º ²", "a\u00a0b\u2003c", "日本 ٣٤ 😀", "e\u0301", ""]:
        classes(s)
    for s in ["Ññ ÑÑ ñÑ a A", "ÀÝ àý ÿ Ÿ", "ſ K µ Μ ς Σ İ ı"]:
        folding(s)
    show("extra cases", re.findall(r"[sk]|μ|σ|i", "ſ K µ Μ ς Σ İ ı", flags=re.I))
    for s in ["canción", "ñu añ", "óóón", "😀ón"]:
        offsets(s)
    print(re.escape("¿qué? a-b_c!"), re.findall(re.escape("¿qué?"), "¿qué? sí"))
    print(re.findall(r"é{2}|é?a", "éé éa a"))


main()
