# SPDX-License-Identifier: Apache-2.0
"""Lookahead and fixed-width lookbehind assertions match CPython."""

import re


def show(pat: str, text: str) -> None:
    m: re.Match | None = re.search(pat, text)
    if m is None:
        print(pat, "NONE")
    else:
        print(pat, m.group(0), m.start())


show(r"foo(?=bar)", "xxfoobarzz")
show(r"foo(?=bar)", "xxfoobaz")
show(r"foo(?!bar)", "xxfoobazzz")
show(r"foo(?!bar)", "xxfoobar")
show(r"(?<=foo)bar", "xxfoobarzz")
show(r"(?<!foo)bar", "xxfoobar")
show(r"(?<!foo)bar", "xxzzbar")
show(r"(?<!\w)word", "xword word")
show(r"(?<=ab|cd)x", "zzcdx")
show(r"(?<=a{2})x", "zaax")
show(r"(?<=a{2,2})x", "zaax")
show(r"\b(?!\d)\w+", "123 abc")

ahead: re.Match | None = re.search(r"(?=(foo))foo", "xxfoo")
print("capahead", "NONE" if ahead is None else ahead.group(1))
behind: re.Match | None = re.search(r"(?<=(foo))bar", "xxfoobar")
print("capbehind", "NONE" if behind is None else behind.group(1))
print(re.split(r"(?<=[.!?])\s+", "One. Two!Three? Four"))

word = "devote"
dyn = rf"(?<!\w){re.escape(word)}(?!\w)"
show(dyn, "devoted devote")
