"""uninative: the unidecode transliteration core, compile-native in both worlds.

beets' dependency lane - and the compile-time-data showcase: 47,576
transliteration entries embedded as literal tables, the same distillation
shape as the llmclient catalog. The transliteration itself is a pure
typed scan over the input.

Semantics mirror Unidecode 1.4.0: codepoints below 0x80 pass through,
the rest answer their block's table entry (or nothing when unassigned).
"""

from __future__ import annotations

import sys

from shims._unidecode_data import BLOCK_DATA, BLOCK_INDEX


def unidecode_char(cp: int) -> str:
    """One codepoint's transliteration."""
    if cp < 0x80:
        return chr(cp)
    block_idx = cp >> 8
    if block_idx > 502:
        return ""
    slot = BLOCK_INDEX[block_idx]
    if slot >= 0:
        return BLOCK_DATA[slot * 256 + (cp & 0xFF)]
    return ""


def unidecode(text: str) -> str:
    """The transliterated text - Unidecode's contract.

    Surrogate halves and out-of-range codepoints answer the empty string,
    matching upstream's behavior for garbage input.
    """
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp < 0x80:
            out.append(ch)
        else:
            out.append(unidecode_char(cp))
    return "".join(out)


def main(argv: list[str]) -> int:
    """CLI receipt: transliterate the probe battery."""
    battery = [
        "hello world",
        "Æüme",  # upstream's own readme example
        "",
        "Ελληνικά",
        "",
        "",
        "naïve café résumé",
        "①②③ circled",
    ]
    if len(argv) > 1:
        battery = [argv[1]]
    for probe in battery:
        print(probe, "->", unidecode(probe))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
