"""tui - compile-native terminal UI, both worlds (issue #1865).

The public package over the `_tui` intrinsic seam. Compiled, the seam is
the runtime's ps_tui.c intrinsics; interpreted under CPython or PyPy for
debugging, the same functions ride the pure-python termios fallback in
`_posix`. Key reads return small int keycodes: printable ascii as itself;
K_UP/K_DOWN/K_RIGHT/K_LEFT, K_ENTER, K_ESC; K_EOF on end of input.
"""

try:
    import _tui as _seam

    _COMPILED = True
except ImportError:
    import tui._posix as _seam

    _COMPILED = False

K_UP = 1000
K_DOWN = 1001
K_RIGHT = 1002
K_LEFT = 1003
K_ENTER = 1004
K_ESC = 1005
K_EOF = -1


def enter_raw() -> None:
    """Put stdin in raw mode (ICANON and ECHO off); pair with exit_raw."""
    _seam.enter_raw()


def exit_raw() -> None:
    """Restore the terminal mode enter_raw saved."""
    _seam.exit_raw()


def width() -> int:
    """The terminal width in columns, 80 when the winsize is unreadable."""
    return _seam.width()


def height() -> int:
    """The terminal height in rows, 24 when the winsize is unreadable."""
    return _seam.height()


def read_key() -> int:
    """Read one key, blocking; the keycode constants name the specials."""
    return _seam.read_key()


def poll_key(ms: int) -> int:
    """Read one key with a millisecond timeout; 0 when the frame expires."""
    return _seam.poll_key(ms)
