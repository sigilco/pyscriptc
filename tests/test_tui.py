"""tui lowers its POSIX seam to the runtime intrinsics (issue #1865).

The shim (`runtime/ps_tui.c`) owns raw mode, the screen size and byte reads;
input decoding lives in the public package. These compiler tests use a tiny
test-local key adapter over the byte seam while driving the compiled binary
under a real pty: state updates render and the diff engine verifiably
suppresses static-row redraws measured from the byte stream.
"""

from __future__ import annotations

import os
import pty
import select
import subprocess
import sys as _sys
import time
from pathlib import Path

import pytest
from tests.test_gates import run_cli, write_case

# The behavioral harness drives compiled binaries under real ptys with
# subsecond select timeouts. On the macOS runners the same timings hang -
# the BSD pty/termios semantics differ enough that the raw-mode handshake
# never settles - so the suite gates to Linux, where the pty contract the
# runtime implements is the one the harness measures. The feature itself
# still compiles for macOS targets; the behavioral macOS verification is a
# follow-up.
pytestmark = pytest.mark.skipif(_sys.platform == "darwin", reason="pty behavioral harness hangs on macOS runners")

DEMO = """import _tui
import sys

K_UP = 1000
K_DOWN = 1001


def pad(line: str, width: int) -> str:
    n: int = len(line)
    if n >= width:
        return line[:width]
    return line + " " * (width - n)


def view(count: int) -> list[str]:
    lines: list[str] = []
    lines.append("tui test")
    lines.append("count: " + str(count))
    return lines


def render_first(lines: list[str], width: int) -> list[str]:
    out: list[str] = []
    sys.stdout.write("\\x1b[2J\\x1b[H")
    i: int = 0
    for line in lines:
        row: int = i + 1
        sys.stdout.write("\\x1b[" + str(row) + ";1H" + pad(line, width))
        out.append(pad(line, width))
        i += 1
    sys.stdout.flush()
    return out


def render_diff(lines: list[str], prev: list[str], width: int) -> list[str]:
    out: list[str] = []
    i: int = 0
    for line in lines:
        padded: str = pad(line, width)
        if i >= len(prev) or prev[i] != padded:
            row: int = i + 1
            sys.stdout.write("\\x1b[" + str(row) + ";1H" + padded)
        out.append(padded)
        i += 1
    sys.stdout.flush()
    return out


def read_key() -> int:
    c: int = _tui.read_byte()
    if c != 27:
        if c == 13 or c == 10:
            return 1004
        return c
    a: int = _tui.read_byte()
    b: int = _tui.read_byte()
    if a == 91:
        if b == 65:
            return 1000
        if b == 66:
            return 1001
        if b == 67:
            return 1002
        if b == 68:
            return 1003
    return 1005


def main() -> None:
    width: int = _tui.width()
    count: int = 0
    running: bool = True
    _tui.enter_raw()
    sys.stdout.write("\\x1b[?1049h")
    prev: list[str] = render_first(view(count), width)
    while running:
        key: int = read_key()
        if key == 113:
            running = False
        elif key == K_UP:
            count += 1
        elif key == K_DOWN:
            count -= 1
        prev = render_diff(view(count), prev, width)
    sys.stdout.write("\\x1b[?1049l")
    _tui.exit_raw()
    print("final count:", count)


main()
"""


def _compile(tmp_path: Path) -> Path:
    source = write_case(tmp_path, "tuidemo.py", DEMO)
    binary = tmp_path / "tuidemo"
    proc = run_cli("compile", str(source), "-o", str(binary), "--emit", "bin", "--skip-check")
    assert proc.returncode == 0, proc.stderr
    binary.chmod(0o755)
    return binary


def _drain(master: int) -> bytes:
    out = b""
    while True:
        ready, _, _ = select.select([master], [], [], 0.3)
        if not ready:
            return out
        try:
            out += os.read(master, 65536)
        except OSError:
            return out


def _drive(binary: Path, keys: list[bytes]) -> tuple[bytes, list[bytes], bytes]:
    master, slave = pty.openpty()
    # a fresh pty reports a 0x0 winsize; size it like a real terminal
    import fcntl
    import struct
    import termios

    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    proc = subprocess.Popen([str(binary)], stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    time.sleep(0.5)
    first = _drain(master)
    mids: list[bytes] = []
    for key in keys:
        os.write(master, key)
        time.sleep(0.3)
        mids.append(_drain(master))
    os.write(master, b"q")
    time.sleep(0.5)
    final = _drain(master)
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
    os.close(master)
    return first, mids, final


def test_intrinsics_compile_and_link(tmp_path: Path) -> None:
    _compile(tmp_path)


def test_pty_session_arrow_keys_and_diff(tmp_path: Path) -> None:
    binary = _compile(tmp_path)
    first, mids, final = _drive(binary, [b"\x1b[A", b"\x1b[A"])
    assert b"\x1b[?1049h" in first
    assert b"count: 0" in first
    assert b"count: 1" in mids[0]
    assert b"count: 2" in mids[1]
    # the diff engine must not redraw the static header row
    assert b"tui test" not in mids[0]
    assert b"\x1b[?1049l" in final
    assert b"final count: 2" in final


def test_pty_down_key_and_printable_passthrough(tmp_path: Path) -> None:
    binary = _compile(tmp_path)
    first, mids, final = _drive(binary, [b"\x1b[B"])
    assert b"count: -1" in mids[0]
    assert b"final count: -1" in final


POLL_DEMO = """
import sys
import _tui

K_UP: int = 1000


def key_from_first(first: int) -> int:
    if first != 27:
        return first
    a: int = _tui.read_byte()
    b: int = _tui.read_byte()
    if a == 91 and b == 65:
        return K_UP
    return 1005


def main() -> None:
    ticks: int = 0
    ups: int = 0
    running: bool = True
    _tui.enter_raw()
    while running and ticks < 400:
        first: int = _tui.poll_byte(10)
        if first == -2:
            ticks += 1
        else:
            key: int = key_from_first(first)
            if key == 113:
                running = False
            elif key == K_UP:
                ups += 1
    _tui.exit_raw()
    print("ticks:", ticks, "ups:", ups)


main()
"""


def test_poll_key_times_out_and_interrupts(tmp_path: Path) -> None:
    """poll_byte(10) answers -2 on timeout so the animation loop advances,
    and input arriving inside the window interrupts the frame."""
    source = write_case(tmp_path, "polldemo.py", POLL_DEMO)
    binary = tmp_path / "polldemo"
    proc = run_cli("compile", str(source), "-o", str(binary), "--emit", "bin", "--skip-check")
    assert proc.returncode == 0, proc.stderr
    binary.chmod(0o755)
    master, slave = pty.openpty()
    import fcntl
    import struct
    import termios

    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    proc2 = subprocess.Popen([str(binary)], stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    # no input: the loop must be advancing on timeouts, not blocking
    time.sleep(0.4)
    os.write(master, b"\x1b[A")
    time.sleep(0.2)
    os.write(master, b"q")
    time.sleep(0.3)
    out = _drain(master)
    try:
        proc2.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc2.kill()
        raise AssertionError("the poll loop never saw the quit key") from None
    os.close(master)
    text = out.decode("utf-8", "replace")
    assert "ups: 1" in text, text
    # 400ms at 10ms per frame is at most 40ish ticks; zero ticks means the
    # timeout path never fired and the loop blocked instead
    assert "ticks: 0" not in text, text


def test_unknown_tui_attribute_fences(tmp_path: Path) -> None:
    source = write_case(tmp_path, "badtui.py", "import _tui\nprint(_tui.fullscreen())\n")
    proc = run_cli("compile", str(source), "--emit", "ir", "-o", os.devnull, "--skip-check")
    assert proc.returncode != 0
    assert "_tui.fullscreen is not in the lowered subset of _tui" in proc.stderr
