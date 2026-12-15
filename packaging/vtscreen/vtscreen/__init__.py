"""vtscreen - the compile-native terminal screen emulation library.

Pure-Python in every world: runs interpreted under CPython for
debugging and lowers through pyscriptc into the static binary.
The public surface mirrors pyte's use pattern (Screen + Stream.feed)
with compile-native internals: an explicit state-machine parser
instead of the generator coroutine, static dispatch instead of
computed attribute lookup.
"""

from .screens import Screen
from .streams import Stream

__all__ = ["Screen", "Stream"]
