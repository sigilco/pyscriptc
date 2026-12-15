"""vtlib - VTxxx terminal screen emulation, compile-native both worlds.

Pure Python under CPython/PyPy for debugging; lowers to native under
pyscriptc. The public surface is Terminal (the screen model) and Parser
(the input state machine); compose them over any byte source - ptylib
for live transport, a file for recordings.
"""

from .parser import Parser
from .terminal import (
    ATTR_BLINK,
    ATTR_BOLD,
    ATTR_FAINT,
    ATTR_INVERSE,
    ATTR_ITALICS,
    ATTR_STRIKETHROUGH,
    ATTR_UNDERSCORE,
    Cell,
    Cursor,
    Terminal,
)

__all__ = [
    "ATTR_BLINK",
    "ATTR_BOLD",
    "ATTR_FAINT",
    "ATTR_INVERSE",
    "ATTR_ITALICS",
    "ATTR_STRIKETHROUGH",
    "ATTR_UNDERSCORE",
    "Cell",
    "Cursor",
    "Parser",
    "Terminal",
]
