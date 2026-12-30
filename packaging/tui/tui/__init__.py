"""tui - compile-native terminal UI, both worlds (issue #1865).

The public package over the `_tui` intrinsic seam. Compiled, the seam is
the runtime's ps_tui.c intrinsics; interpreted under CPython or PyPy for
debugging, the same functions ride the pure-python termios fallback in
`_posix`. Byte reads are decoded by `tui.input`: a streaming CSI/SS3,
Kitty-key, mouse, paste, focus, reply, resize and cross-thread wake event
surface. The legacy small integer `read_key`/`poll_key` API remains as a
compatibility adapter over that decoder.
"""

try:
    import _tui as _seam

    _COMPILED = True
except ImportError:
    from . import _posix as _seam

    _COMPILED = False

from .input import (
    EV_EOF,
    EV_FOCUS,
    EV_KEY,
    EV_MOUSE,
    EV_NONE,
    EV_PASTE,
    EV_REPLY,
    EV_RESIZE,
    EV_TEXT,
    EV_WAKE,
    K_BACKTAB,
    K_DELETE,
    K_DOWN,
    K_END,
    K_ENTER,
    K_EOF,
    K_ESC,
    K_F1,
    K_F2,
    K_F3,
    K_F4,
    K_F5,
    K_F6,
    K_F7,
    K_F8,
    K_F9,
    K_F10,
    K_F11,
    K_F12,
    K_HOME,
    K_INSERT,
    K_LEFT,
    K_PGDN,
    K_PGUP,
    K_RIGHT,
    K_UP,
    MOD_ALT,
    MOD_CTRL,
    MOD_SHIFT,
    MOD_SUPER,
    MOUSE_PRESS,
    MOUSE_RELEASE,
    InputDecoder,
    InputEvent,
    make_event,
)

__all__ = [
    "EV_EOF",
    "EV_FOCUS",
    "EV_KEY",
    "EV_MOUSE",
    "EV_NONE",
    "EV_PASTE",
    "EV_REPLY",
    "EV_RESIZE",
    "EV_TEXT",
    "EV_WAKE",
    "K_BACKTAB",
    "K_DELETE",
    "K_DOWN",
    "K_END",
    "K_ENTER",
    "K_EOF",
    "K_ESC",
    "K_F1",
    "K_F2",
    "K_F3",
    "K_F4",
    "K_F5",
    "K_F6",
    "K_F7",
    "K_F8",
    "K_F9",
    "K_F10",
    "K_F11",
    "K_F12",
    "K_HOME",
    "K_INSERT",
    "K_LEFT",
    "K_PGDN",
    "K_PGUP",
    "K_RIGHT",
    "K_UP",
    "MOD_ALT",
    "MOD_CTRL",
    "MOD_SHIFT",
    "MOD_SUPER",
    "MOUSE_PRESS",
    "MOUSE_RELEASE",
    "InputDecoder",
    "InputEvent",
    "enter_raw",
    "exit_raw",
    "width",
    "height",
    "read_event",
    "poll_event",
    "read_key",
    "poll_key",
    "wake",
]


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


def _eof_event() -> InputEvent:
    return make_event(EV_EOF)


def wake() -> None:
    """Wake a blocked input read from another thread, answering EV_WAKE."""
    _seam.wake()


def _enter_screen() -> None:
    """Mark the alternate-screen lifecycle for fatal-signal repair."""
    _seam.enter_screen()


def _exit_screen() -> None:
    """Clear the alternate-screen fatal repair marker after normal teardown."""
    _seam.exit_screen()


def read_event() -> InputEvent:
    """Read one decoded input event, blocking until one completes."""
    decoder = InputDecoder()
    while True:
        byte = _seam.read_byte()
        if byte < 0:
            return _eof_event()
        if byte == 256:
            return decoder.inject_resize(width(), height())
        if byte == 257:
            return make_event(EV_WAKE)
        ev = decoder.feed_byte(byte)
        if ev.kind != EV_NONE:
            return ev
    return _eof_event()


def poll_event(ms: int) -> InputEvent:
    """Read one decoded input event with a millisecond timeout.

    The answer is EV_NONE when the frame expires. A pending lone ESC flushes
    as K_ESC on timeout. Compile-native module slots cannot hold the decoder
    object, so a frame that expires in the middle of a sequence abandons that
    partial sequence; applications needing timeout-independent partial state
    own an InputDecoder themselves.
    """
    decoder = InputDecoder()
    while True:
        byte = _seam.poll_byte(ms)
        if byte == -2:
            return decoder.flush()
        if byte == -1:
            return _eof_event()
        if byte == 256:
            return decoder.inject_resize(width(), height())
        if byte == 257:
            return make_event(EV_WAKE)
        ev = decoder.feed_byte(byte)
        if ev.kind != EV_NONE:
            return ev
    return _eof_event()


def _keycode_of(ev: InputEvent) -> int:
    if ev.kind == EV_EOF:
        return K_EOF
    if ev.kind == EV_KEY:
        return ev.key
    if ev.kind == EV_TEXT and len(ev.text) == 1:
        return ord(ev.text)
    return 0


def read_key() -> int:
    """Compatibility adapter: read events until one maps to a legacy keycode."""
    while True:
        key = _keycode_of(read_event())
        if key != 0:
            return key
    return K_EOF


def poll_key(ms: int) -> int:
    """Compatibility adapter over poll_event; 0 when no keycode is ready."""
    return _keycode_of(poll_event(ms))
