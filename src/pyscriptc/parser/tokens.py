"""Token records for the native parser lane (#2366).

The token stream mirrors CPython's `tokenize` exactly — same kind names,
same (row, col) coordinates, same physical-line text — so the differential
harness compares the two byte-for-byte without a conversion layer. The
records are typed dataclasses because the parser is the first large-scale
producer of the typed-tree discipline the frontend eventually consumes.
"""

from dataclasses import dataclass


@dataclass
class Tok:
    kind: str
    text: str
    srow: int
    scol: int
    erow: int
    ecol: int
    line: str


@dataclass
class TokenizeError:
    message: str
    row: int
    col: int
