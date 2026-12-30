# SPDX-License-Identifier: Apache-2.0
"""tui fatal-signal receipt: SIGTERM restores the saved POSIX terminal mode
before the process dies, in both compiled and interpreted worlds. Run with
    python packaging/tui/tests/test_fatal.py
Exits 0 on pass, 1 otherwise."""

import os
import pty
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import time

from _native import compile_native_failure

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

PROBE = """import tui
from tui.loop import enter, leave

enter()
i: int = 0
while i < 200:
    tui.poll_event(50)
    i = i + 1
leave()
"""

ENTER_SEQ = b"\x1b[?1049h\x1b[?25l"
EXIT_SEQ = b"\x1b[?25h\x1b[?1049l"


def wait_for_raw(slave: int, before_lflag: int) -> bool:
    mask = termios.ICANON | termios.ECHO
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if termios.tcgetattr(slave)[3] & mask != before_lflag & mask:
            return True
        time.sleep(0.02)
    return False


def run_child(command: list[str], env: dict[str, str]) -> bool:
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    mask = termios.ICANON | termios.ECHO
    if before[3] & mask != mask:
        os.close(master)
        os.close(slave)
        print("pty did not start in canonical echo mode")
        return False
    proc = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True)
    try:
        if not wait_for_raw(slave, before[3]):
            print("child did not enter raw mode")
            proc.kill()
            proc.wait(timeout=5)
            return False
        os.kill(proc.pid, signal.SIGTERM)
        rc = proc.wait(timeout=5)
        after = termios.tcgetattr(slave)
        if rc != -signal.SIGTERM:
            print("wrong child exit:", rc)
            return False
        if after[3] & mask != before[3] & mask:
            print("termios not restored: before", before[3], "after", after[3])
            return False
        out = b""
        os.set_blocking(master, False)
        end = time.time() + 1.0
        while time.time() < end:
            try:
                part = os.read(master, 4096)
            except BlockingIOError:
                if out.endswith(EXIT_SEQ):
                    break
                time.sleep(0.02)
                continue
            except OSError:
                break
            if not part:
                break
            out += part
        if out != ENTER_SEQ + EXIT_SEQ:
            print("fatal screen teardown bytes wrong:", repr(out))
            return False
        return True
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
        os.close(slave)


def main() -> int:
    work = tempfile.mkdtemp(prefix="tui-fatal-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "tui"), os.path.join(prog, "tui"))
    for root, dirs, _files in os.walk(os.path.join(prog, "tui")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)

    binary = os.path.join(work, "prog.bin")
    candidates = [
        os.path.join(repo, ".venv", "bin", "python"),
        os.path.expanduser("~/repos/pyscriptc/.venv/bin/python"),
        sys.executable,
    ]
    compiler = candidates[0]
    for cand in candidates:
        if os.path.isfile(cand):
            compiler = cand
            break
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(repo, "src")
    proc = subprocess.run(
        [
            compiler,
            "-m",
            "pyscriptc",
            "build",
            prog,
            "--skip-check",
            "--emit",
            "bin",
            "--embed-python",
            "host",
            "-o",
            binary,
        ],
        capture_output=True,
        timeout=900,
        env=env,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-900:])
        return 1
    native_failure = compile_native_failure(binary)
    if native_failure:
        print(native_failure)
        return 1

    if not run_child([binary], dict(os.environ)):
        print("compiled fatal teardown: FAIL")
        return 1
    print("compiled fatal teardown: PASS")

    env = dict(os.environ)
    env["PYTHONPATH"] = prog
    if not run_child([sys.executable, os.path.join(prog, "__main__.py")], env):
        print("interpreted fatal teardown: FAIL")
        return 1
    print("interpreted fatal teardown: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
