"""Computed constant expressions in enum bodies and tuple indexes.

Before the consolidation the member extraction matched literal constants
only, so `GREEN = 1 + 1` fenced as not-an-integer-constant. The shared
compile-time evaluator folds the expression through the same algebra the
IR positions use (issue #1773), and CPython's answers match exactly.
"""

from enum import Enum, IntEnum


class Color(Enum):
    RED = 1
    GREEN = 1 + 1
    BLUE = 1 << 2


class Big(IntEnum):
    BASE = 2**4
    STEP = (3 * 7) - 5
    NEG = 0 - 4


def main() -> None:
    print(Color.RED.value, Color.GREEN.value, Color.BLUE.value)
    print(Big.BASE.value, Big.STEP.value, Big.NEG.value)
    pair = (10, 20, 30)
    print(pair[1 + 1], pair[2 - 3], pair[-1])
    print(Big.BASE + Big.STEP)


main()
