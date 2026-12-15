"""wcwidth: terminal cell widths per UAX #11.

The package shape every pyscriptc ecosystem package follows: the same
`import wcwidth` spelling runs on CPython through this pure-Python twin
and lowers to the wasm2c-embedded unicode-width crate when compiling
with `--ffi packaging/adapters/pyscriptc-width/ffi.toml`.

The twin implements the same width semantics over `unicodedata`:
zero-width combining and format characters count 0, wide and fullwidth
count 2, control characters count 0 (the crate's semantic — POSIX
wcwidth answers -1, this surface deliberately does not), everything
else counts 1.
"""

from __future__ import annotations

import unicodedata


def width_char(cp: int) -> int:
    """The cell width of one scalar value passed by codepoint."""
    try:
        ch = chr(cp)
    except (ValueError, OverflowError):
        return -1
    if 0xD800 <= cp <= 0xDFFF or cp > 0x10FFFF:
        # Not a scalar value: the crate's char::from_u32 refuses these.
        return -1
    category = unicodedata.category(ch)
    if category in ("Mn", "Me", "Cf", "Cc", "Cs"):
        return 0
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def width_str(text: str) -> int:
    """The cell width of a string: the sum of its characters' widths."""
    return sum(width_char(ord(ch)) for ch in text)


__all__ = ["width_str", "width_char"]
