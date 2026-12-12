"""Constant expressions in fold positions (issue #1773).

The shared compile-time evaluator answers arithmetic/comparison/unary
expressions wherever a fold position asks for a constant: `abs` of a
subtraction, `chr` of an addition, `str` of a multiplication, nested
mixing. Before the consolidation each position extracted only literal
constants and unary +/-, so these computed at runtime — same answer,
proving the fold is invisible where it must be and exact where it fires.
"""


def probe() -> int:
    total = abs(2 - 5)
    total += abs(-(3 * 4) + 1)
    total += ord(chr(64 + 2))
    total += len(str(10 * 10))
    total += len(str((7 // 2) + (7 % 2)))
    if 1 + 2 == 3:
        total += 1
    if not (5 < 4):
        total += 2
    total += abs((2**5) - 40)
    total += int(2.9 * 2)
    return total


print(probe())
