"""The pure-python POSIX fallback for the `_tui` seam - interpreted world only.

Mirrors `runtime/ps_tui.c` exactly: raw mode is ICANON|ECHO off with
VMIN=1/VTIME=0 on fd 0, the size answers the stdout winsize with an 80x24
default, and byte reads expose the input stream without terminal-protocol
policy. This module never executes when compiled: the optional-import
guard binds the `_tui` intrinsics branch statically, so the island notes
its stdlib imports draw here are inert.
"""

import os
import select
import signal
import sys
import termios

_state: dict[str, object] = {
    "saved": None,
    "input": b"",
    "input_pos": 0,
    "wake_r": -1,
    "wake_w": -1,
    "old_winch": None,
    "old_wakeup": -1,
    "old_fatal": {},
    "screen_active": False,
}


def _winch(_signum, _frame) -> None:
    # The wakeup pipe carries the event; the handler only has to exist so
    # Python writes the signal byte there.
    return


def enter_screen() -> None:
    _state["screen_active"] = True


def exit_screen() -> None:
    _state["screen_active"] = False


def _fatal(signum, _frame) -> None:
    # Fatal terminal signals are process lifecycle, not input. Repair the
    # screen escape state and termios first, then redeliver the original
    # semantics. Python's default SIGINT handler raises KeyboardInterrupt
    # after the terminal is safe.
    old = _state["old_fatal"].get(signum, signal.SIG_DFL)
    if _state["screen_active"]:
        tail = b"\x1b[?25h\x1b[?1049l"
        _state["screen_active"] = False
        try:
            while tail:
                written = os.write(1, tail)
                if written <= 0:
                    break
                tail = tail[written:]
        except OSError:
            pass
    exit_raw()
    if callable(old):
        old(signum, _frame)
        raise SystemExit(128 + signum)
    os.kill(os.getpid(), signum)
    os._exit(128 + signum)


def _install_fatal() -> None:
    if _state["saved"] is None:
        return
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
        if sig in _state["old_fatal"]:
            continue
        try:
            old = signal.getsignal(sig)
            if old == signal.SIG_IGN:
                continue
            previous = signal.signal(sig, _fatal)
            _state["old_fatal"][sig] = previous
        except (OSError, ValueError):
            pass


def enter_raw() -> None:
    # best effort, matching the intrinsic: a stdin that is not a terminal
    # (a pipe, a file) cannot take termios attributes and the raw-mode
    # request is simply inert there.
    try:
        saved = termios.tcgetattr(0)
    except (OSError, termios.error):
        saved = None
    if saved is not None:
        _state["saved"] = saved
        raw = termios.tcgetattr(0)
        raw[3] = raw[3] & ~(termios.ICANON | termios.ECHO)
        raw[6][termios.VMIN] = 1
        raw[6][termios.VTIME] = 0
        termios.tcsetattr(0, termios.TCSAFLUSH, raw)

    _install_fatal()

    if _state["wake_r"] < 0:
        read_fd = -1
        write_fd = -1
        try:
            read_fd, write_fd = os.pipe()
            os.set_blocking(read_fd, False)
            os.set_blocking(write_fd, False)
            old_wakeup = signal.set_wakeup_fd(write_fd)
            old_winch = signal.getsignal(signal.SIGWINCH)
            signal.signal(signal.SIGWINCH, _winch)
            _state["wake_r"] = read_fd
            _state["wake_w"] = write_fd
            _state["old_wakeup"] = old_wakeup
            _state["old_winch"] = old_winch
        except (OSError, ValueError):
            if read_fd >= 0:
                os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)


def exit_raw() -> None:
    # inverse order of enter: signal hook and wake pipe first, termios last
    if _state["old_winch"] is not None:
        signal.signal(signal.SIGWINCH, _state["old_winch"])
        _state["old_winch"] = None
    if _state["wake_w"] >= 0:
        signal.set_wakeup_fd(_state["old_wakeup"])
        os.close(_state["wake_r"])
        os.close(_state["wake_w"])
        _state["wake_r"] = -1
        _state["wake_w"] = -1
        _state["old_wakeup"] = -1
    saved = _state["saved"]
    if saved is not None:
        try:
            termios.tcsetattr(0, termios.TCSAFLUSH, saved)
            _state["saved"] = None
        except (OSError, termios.error):
            pass
    for sig, old in list(_state["old_fatal"].items()):
        try:
            signal.signal(sig, old)
        except (OSError, ValueError):
            pass
    _state["old_fatal"] = {}


def width() -> int:
    try:
        return os.get_terminal_size(sys.stdout.fileno()).columns
    except OSError:
        return 80


def height() -> int:
    try:
        return os.get_terminal_size(sys.stdout.fileno()).lines
    except OSError:
        return 24


def _take_wake() -> int:
    wake = _state["wake_r"]
    if wake < 0:
        return 0
    try:
        data = os.read(wake, 1)
    except BlockingIOError:
        return 0
    if not data:
        return 0
    return data[0]


def _wake_value(byte: int) -> int:
    if byte == 165:
        return 257
    # Python's wakeup fd carries every signal number, while the compiled
    # shim writes only its own resize byte. Filter the noise here so an
    # unrelated signal cannot masquerade as a terminal resize.
    if byte == signal.SIGWINCH:
        return 256
    return 0


def wake() -> None:
    """Wake a blocked reader from another thread; no-op before enter_raw."""
    fd = _state["wake_w"]
    if fd < 0:
        return
    try:
        os.write(fd, bytes([165]))
    except (BlockingIOError, OSError):
        pass


def _read_input() -> int:
    data = _state["input"]
    pos = _state["input_pos"]
    if pos < len(data):
        byte = data[pos]
        _state["input_pos"] = pos + 1
        return byte
    data = os.read(0, 1024)
    if not data:
        return -1
    _state["input"] = data
    _state["input_pos"] = 1
    return data[0]


def read_byte() -> int:
    """Read one input byte, blocking; -1 eof, 256 resize, 257 app wake."""
    if _state["input_pos"] < len(_state["input"]):
        return _read_input()
    wake = _state["wake_r"]
    fds = [0, wake] if wake >= 0 else [0]
    while True:
        ready = select.select(fds, [], [])[0]
        if wake >= 0 and wake in ready:
            code = _take_wake()
            if code:
                return _wake_value(code)
        if 0 in ready:
            return _read_input()


def poll_byte(ms: int) -> int:
    """Read one byte with a timeout; -2 timeout, -1 eof, 256 resize, 257 app wake."""
    if _state["input_pos"] < len(_state["input"]):
        return _read_input()
    wake = _state["wake_r"]
    fds = [0, wake] if wake >= 0 else [0]
    ready = select.select(fds, [], [], ms / 1000.0)[0]
    if not ready:
        return -2
    if wake >= 0 and wake in ready:
        code = _take_wake()
        if code:
            return _wake_value(code)
    if 0 in ready:
        return _read_input()
    return -2
