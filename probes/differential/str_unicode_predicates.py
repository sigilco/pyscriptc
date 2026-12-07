# SPDX-License-Identifier: Apache-2.0
"""str.isalpha, isalnum and isspace answer from the Unicode tables.

The predicates used to raise NotImplementedError for any code point
the ASCII tables could not classify; the category tables ps_unicode.c
already carries answer the question the way CPython does: every L is
a letter, every N a number, and the whitespace property is the
separator categories plus U+0085 (issue #1591). The probe sweeps the
Latin-1 supplement and samples the BMP alphabet blocks, printing only
the non-trivial answers so the diff pins the exact boundary shapes.
"""


def main() -> None:
    tests: list[str] = ["é", "²", "—", "a", "1", " ", " ", "\u0085", "µ", "ª", "०", " ", "", "ᾼ"]
    for ch in tests:
        print(ch.isalpha(), ch.isalnum(), ch.isspace())
    digits: list[str] = ["²", "³", "½", "¾", "5", "५", "⅓", "㈩", "𝟟", "a"]
    for ch in digits:
        print(ch.isdigit(), ch.isdecimal(), ch.isnumeric())
    cp: int = 0x80
    while cp < 0x100:
        ch = chr(cp)
        row: str = ("1" if ch.isalpha() else "0") + ("1" if ch.isalnum() else "0") + ("1" if ch.isspace() else "0")
        if row != "000":
            print(hex(cp), row)
        cp = cp + 1


main()
