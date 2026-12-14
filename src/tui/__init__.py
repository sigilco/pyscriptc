"""tui — the immediate-mode terminal seam, pure-Python half.

The package shape every pyscriptc library follows (issue #1865): the same
`import tui` runs under CPython for debugging — this module, real termios
calls against the real terminal — and the compiler recognizes the identical
spellings and lowers them to the runtime intrinsics in `runtime/ps_tui.c`.
One contract, both worlds.

Key reads answer small int keycodes: printable ascii as itself; 1000 up,
1001 down, 1002 right, 1003 left; 1004 enter, 1005 esc, -1 eof;\npoll_key(ms) answers 0 on timeout. The
alternate screen, the line padding and the line-diff renderer are plain
stdout writes and stay user-side.
"""

from __future__ import annotations

import os

_saved: list | None = None

if os.name == "posix":
    import termios

    def enter_raw() -> None:
        global _saved
        fd = 0
        _saved = termios.tcgetattr(fd)
        raw = termios.tcgetattr(fd)
        raw[3] &= ~(termios.ICANON | termios.ECHO)
        raw[6][termios.VMIN] = 1
        raw[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSAFLUSH, raw)

    def exit_raw() -> None:
        if _saved is not None:
            termios.tcsetattr(0, termios.TCSAFLUSH, _saved)

    def _read_byte() -> int:
        data = os.read(0, 1)
        if not data:
            return -1
        return data[0]

    def _key_of(c: int) -> int:
        if c != 0x1B:
            if c in (13, 10):
                return 1004
            return c
        first = _read_byte()
        if first < 0:
            return 1005
        second = _read_byte()
        if second < 0:
            return 1005
        if first == ord("["):
            if second == ord("A"):
                return 1000
            if second == ord("B"):
                return 1001
            if second == ord("C"):
                return 1002
            if second == ord("D"):
                return 1003
        return 1005

    def read_key() -> int:
        c = _read_byte()
        if c < 0:
            return -1
        return _key_of(c)

    def poll_key(ms: int) -> int:
        """The animation-loop read: 0 on timeout, the keycode on input."""
        import select

        ready, _, _ = select.select([0], [], [], ms / 1000.0)
        if not ready:
            return 0
        c = _read_byte()
        if c < 0:
            return -1
        return _key_of(c)

else:
    # The Windows half degrades exactly the way the compiled stub does:
    # raw mode is a no-op, the size answers the default, key reads eof.
    def enter_raw() -> None:
        pass

    def exit_raw() -> None:
        pass

    def read_key() -> int:
        return -1

    def poll_key(ms: int) -> int:
        return 0


def width() -> int:
    try:
        return os.get_terminal_size(1).columns
    except OSError:
        return 80


def height() -> int:
    try:
        return os.get_terminal_size(1).lines
    except OSError:
        return 24


__all__ = ["enter_raw", "exit_raw", "width", "height", "read_key", "poll_key"]
