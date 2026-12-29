"""tui pty receipt: the loop composition driven on a real pseudo-terminal,
both worlds. Raw mode must be live (input echo suppressed), keycodes
decode (printable as itself, the up-arrow escape as 1000), and teardown
restores the terminal. Run with any python:
    python packaging/tui/tests/test_pty.py
Exits 0 on pass, 1 otherwise."""

import fcntl
import os
import pty
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
import time

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

# the app both worlds run: enter the terminal, paint a frame, echo keycodes
# into a second frame until q, restore. Written so the same file compiles
# and runs interpreted.
APP = """from tui.loop import emit, enter, leave
from tui import read_key

scr = enter()
scr.write_text(0, 0, "ready", -1, -1, 0)
emit(scr)
seen: list[str] = []
while True:
    k = read_key()
    if k == 113:
        break
    seen.append(str(k))
line = "keys:"
for s in seen:
    line += s + ","
scr.write_text(0, 1, line, -1, -1, 0)
emit(scr)
leave()
print("bye")
"""


def check(label: str, rc, out: bytes) -> bool:
    text = out.decode(errors="replace")
    ok = True
    for name, verdict in [
        ("rc 0", rc == 0),
        ("ready frame", "ready" in text),
        ("keycodes 97,1000", "keys:97,1000" in text),
        ("teardown", "\x1b[?1049l" in text),
        ("echo suppressed", "aa" not in text),
    ]:
        if not verdict:
            print(f"{label}: FAIL {name}")
            print("tail:", repr(out[-200:]))
            ok = False
    if ok:
        print(f"{label}: PASS")
    return ok


def main() -> int:
    work = tempfile.mkdtemp(prefix="tui-pty-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "tui"), os.path.join(prog, "tui"))
    for root, dirs, _files in os.walk(os.path.join(prog, "tui")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(APP)

    ok = True
    # interpreted world: the fallback termios implementation on the pty
    env = dict(os.environ)
    env["PYTHONPATH"] = prog
    rc, out = drive_env([sys.executable, os.path.join(prog, "__main__.py")], dict(env))
    ok = check("interpreted", rc, out) and ok

    # compiled world: the ps_tui.c intrinsics on the pty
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
        print("compile failed:", proc.stderr.decode()[-600:])
        return 1
    print("compile: PASS")
    rc, out = drive_env([binary], dict(os.environ))
    ok = check("compiled", rc, out) and ok
    return 0 if ok else 1


def drive_env(cmd: list, env: dict) -> tuple:
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, close_fds=True, env=env)
    os.close(slave)
    out = b""

    def drain(t: float) -> None:
        nonlocal out
        end = time.time() + t
        while time.time() < end:
            r, _w, _x = select.select([master], [], [], 0.2)
            if not r:
                continue
            try:
                data = os.read(master, 4096)
            except OSError:
                break
            if not data:
                break
            out += data

    drain(1.5)
    os.write(master, b"a")
    drain(0.6)
    os.write(master, b"\x1b[A")
    drain(0.6)
    os.write(master, b"q")
    drain(1.0)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        os.close(master)
        return None, b"timeout"
    drain(0.5)
    os.close(master)
    return proc.returncode, out


if __name__ == "__main__":
    sys.exit(main())
