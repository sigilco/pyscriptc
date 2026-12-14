"""The tui CPython twin runs the same program under the interpreter.

The package shape (issue #1865): `import tui` resolves to the shipped
pure-Python module under CPython — real termios against the real terminal —
while the compiler lowers the identical spellings to the runtime intrinsics.
The behavioral harness drives the same demo program the compiled-side tests
use, run under the CPython interpreter, and the byte-stream expectations are
the same shape: arrow keys parse as keycodes, state updates render.
"""

from __future__ import annotations

import os
import pty
import subprocess
import sys
import time
from pathlib import Path

from tests.test_gates import write_case
from tests.test_tui import DEMO, _drain

ROOT = Path(__file__).resolve().parents[1]


def _drive_cpython(script: Path, keys: list[bytes]) -> tuple[bytes, list[bytes], bytes]:
    master, slave = pty.openpty()
    import fcntl
    import struct
    import termios

    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    proc = subprocess.Popen(
        [sys.executable, str(script)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
        env=env,
    )
    os.close(slave)
    time.sleep(0.7)
    first = _drain(master)
    mids: list[bytes] = []
    for key in keys:
        os.write(master, key)
        time.sleep(0.4)
        mids.append(_drain(master))
    os.write(master, b"q")
    time.sleep(0.6)
    final = _drain(master)
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
    os.close(master)
    return first, mids, final


def test_twin_importable_surface() -> None:
    sys.path.insert(0, str(ROOT / "src"))
    try:
        import tui

        for name in ("enter_raw", "exit_raw", "width", "height", "read_key", "poll_key"):
            assert callable(getattr(tui, name)), name
        assert sorted(tui.__all__) == ["enter_raw", "exit_raw", "height", "poll_key", "read_key", "width"]
    finally:
        sys.path.remove(str(ROOT / "src"))


def test_twin_size_defaults_off_tty() -> None:
    probe = subprocess.run(
        [sys.executable, "-c", "import tui; print(tui.width(), tui.height())"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == "80 24"


def test_twin_poll_key_timeout_and_interrupt(tmp_path: Path) -> None:
    probe = write_case(
        tmp_path,
        "pollprobe.py",
        """
import sys
import tui

tui.enter_raw()
first: int = tui.poll_key(30)
second: int = tui.poll_key(800)
tui.exit_raw()
print("first:", first, "second:", second)
""",
    )
    import pty
    import time as _time

    master, slave = pty.openpty()
    proc = subprocess.Popen(
        [sys.executable, str(probe)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
    )
    os.close(slave)
    _time.sleep(0.4)
    os.write(master, b"x")
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise AssertionError("twin poll probe hung") from None
    out = b""
    while True:
        try:
            out += os.read(master, 4096)
        except OSError:
            break
    os.close(master)
    text = out.decode("utf-8", "replace")
    assert "first: 0" in text, text
    assert "second: 120" in text, text


def test_twin_pty_session_arrow_keys(tmp_path: Path) -> None:
    script = write_case(tmp_path, "tuidemo.py", DEMO)
    first, mids, final = _drive_cpython(script, [b"\x1b[A", b"\x1b[A"])
    assert b"tui test" in first
    assert b"count: 0" in first
    assert b"count: 1" in mids[0]
    assert b"count: 2" in mids[1]
    assert b"final count: 2" in final
