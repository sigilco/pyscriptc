"""tui resize receipt: SIGWINCH wakes the input seam through the wake pipe,
both worlds, and read_event surfaces the new winsize as EV_RESIZE. Run with:
    python packaging/tui/tests/test_resize.py
Exits 0 on pass, 1 otherwise."""

import fcntl
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

PROBE = """import tui

tui.enter_raw()
ev = tui.read_event()
print("event", ev.kind, ev.x, ev.y)
tui.exit_raw()
"""


def drain(master: int) -> bytes:
    import select

    out = b""
    while True:
        ready = select.select([master], [], [], 0.2)[0]
        if not ready:
            return out
        try:
            chunk = os.read(master, 65536)
        except OSError:
            return out
        if not chunk:
            return out
        out += chunk


def drive(command: list[str], env: dict[str, str]) -> bool:
    master, slave = os.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    proc = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, close_fds=True, env=env)
    os.close(slave)
    time.sleep(0.6)
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
    os.kill(proc.pid, signal.SIGWINCH)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        print("resize probe did not wake")
        os.close(master)
        return False
    out = drain(master)
    os.close(master)
    if b"event 6 100 30" not in out:
        print("missing resize event:", out)
        return False
    return True


def main() -> int:
    work = tempfile.mkdtemp(prefix="tui-resize-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "tui"), os.path.join(prog, "tui"))
    for root, dirs, _files in os.walk(os.path.join(prog, "tui")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)

    env = dict(os.environ)
    env["PYTHONPATH"] = prog
    if not drive([sys.executable, os.path.join(prog, "__main__.py")], env):
        return 1
    print("resize interpreted: PASS")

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
    compile_env = dict(os.environ)
    compile_env["PYTHONPATH"] = os.path.join(repo, "src")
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
        env=compile_env,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-900:])
        return 1
    if not drive([binary], dict(os.environ)):
        return 1
    print("resize compiled: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
