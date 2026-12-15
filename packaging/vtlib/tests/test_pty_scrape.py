"""vtlib x ptylib integration receipt: a compiled binary spawns a shell
on a ptylib pseudo-terminal, scrapes the full session byte stream through
vtlib, and prints the same screen/scrollback digest as the interpreted
package. Run with any python:
    python packaging/vtlib/tests/test_pty_scrape.py
Exits 0 on byte-identical, 1 with a diff otherwise. Linux only: forkpty
is the posix terminal seam. Skips (exit 0) when zig is not on PATH."""

import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))
adapter = os.path.join(repo, "packaging", "adapters", "pyscriptc-pty")

# The shell session the harness scrapes. Non-interactive `sh -c`: no
# prompt, no input echo, single deterministic byte stream. Covers SGR
# color, scrolling well past the visible rows, and wide glyphs.
SCRIPT = (
    "printf '\\\\033[1;31mRED\\\\033[0m plain\\\\n'; "
    "i=1; while [ $i -le 30 ]; do printf 'scroll-line-%02d\\\\n' \\\"$i\\\"; i=$((i+1)); done; "
    "printf 'wide \\\\xe4\\\\xb8\\\\xad\\\\xe6\\\\x96\\\\x87 end\\\\n'; "
    "printf 'done-marker\\\\n'"
)

PROBE = """import time

from ptylib import spawn
from vtlib import Parser, Terminal

SCRIPT = (
    "printf '\\\\033[1;31mRED\\\\033[0m plain\\\\n'; "
    "i=1; while [ $i -le 30 ]; do printf 'scroll-line-%02d\\\\n' \\\"$i\\\"; i=$((i+1)); done; "
    "printf 'wide \\\\xe4\\\\xb8\\\\xad\\\\xe6\\\\x96\\\\x87 end\\\\n'; "
    "printf 'done-marker\\\\n'"
)


def run() -> None:
    t: Terminal = Terminal(80, 24, 100)
    parser: Parser = Parser(t)
    p = spawn("/bin/sh", ["-c", SCRIPT], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
    out: bytes = b""
    exited: bool = False
    for _ in range(600):
        out += p.read()
        if not exited and p.poll():
            exited = True
        if exited:
            # the child is gone; drain the kernel buffer fully, then stop
            # after two empty reads in a row
            rest: bytes = p.read()
            out += rest
            if len(rest) == 0 and len(p.read()) == 0:
                break
        else:
            time.sleep(0.02)
    p.close()
    text: str = out.decode("utf-8")
    parser.feed(text)
    print("fed-bytes", len(out))
    print("scrollback", t.scrollback_rows())
    for r in range(t.scrollback_rows()):
        line: str = t.scrollback_text(r)
        if line:
            print("sb" + str(r) + ":" + line)
    for y in range(24):
        line2: str = t.line_text(y)
        if line2:
            print(str(y) + ":" + line2)
    print("exit", p.exit_code)


run()
"""


def main() -> int:
    if sys.platform != "linux":
        print("skip: forkpty is the posix terminal seam")
        return 0
    if shutil.which("zig") is None and shutil.which("gcc") is None and shutil.which("cc") is None:
        print("skip: no C compiler for the twin shim")
        return 0

    work = tempfile.mkdtemp(prefix="vtlib-pty-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "vtlib"), os.path.join(prog, "vtlib"))
    ptydst = os.path.join(prog, "ptylib")
    os.makedirs(ptydst)
    for name in os.listdir(os.path.join(repo, "src", "ptylib")):
        if name.endswith(".py"):
            shutil.copy(os.path.join(repo, "src", "ptylib", name), os.path.join(ptydst, name))
    for root, dirs, _files in os.walk(prog):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)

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

    binary = os.path.join(work, "prog.bin")
    proc = subprocess.run(
        [
            compiler,
            "-m",
            "pyscriptc",
            "compile",
            prog,
            "--skip-check",
            "--emit",
            "bin",
            "--ffi",
            os.path.join(adapter, "ffi.toml"),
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
    print("compile: PASS")

    proc = subprocess.run([binary], capture_output=True, timeout=120)
    if proc.returncode != 0:
        print("compiled run failed:", proc.stderr.decode()[-300:])
        return 1
    compiled = proc.stdout

    # the interpreted twin drives the ctypes shim build of the same adapter
    cc = shutil.which("zig") or shutil.which("gcc") or shutil.which("cc")
    shim = os.path.join(work, "libpty-shim.so")
    runtime = os.path.join(repo, "src", "pyscriptc", "runtime")
    cmd = [cc, "cc", "-shared", "-fPIC", "-O2"] if shutil.which("zig") else [cc, "-shared", "-fPIC", "-O2"]
    proc = subprocess.run(
        cmd
        + [
            "-o",
            shim,
            os.path.join(adapter, "ps_ffi_pty.c"),
            os.path.join(adapter, "ps_rt_stub.c"),
            "-I",
            runtime,
            "-lutil",
        ],
        capture_output=True,
        timeout=300,
    )
    if proc.returncode != 0:
        print("twin shim build failed:", proc.stderr.decode()[-300:])
        return 1
    env["PTYIO_SHARED"] = shim
    proc = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")],
        capture_output=True,
        timeout=120,
        env=env,
    )
    if proc.returncode != 0:
        print("interpreted run failed:", proc.stderr.decode()[-300:])
        return 1
    interpreted = proc.stdout

    if compiled == interpreted:
        print("two worlds byte-identical: PASS")
        print(compiled.decode()[:400])
        return 0
    print("two worlds byte-identical: FAIL")
    for i, (a, b) in enumerate(zip(compiled.split(b"\n"), interpreted.split(b"\n"), strict=False)):
        if a != b:
            print("first diff line", i, ":", a[:80], "vs", b[:80])
            break
    return 1


if __name__ == "__main__":
    sys.exit(main())
