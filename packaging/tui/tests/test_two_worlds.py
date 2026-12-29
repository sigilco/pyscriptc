"""tui two-world receipt: the compiled binary answers the seam's non-tty
surface byte-identically to the interpreted termios fallback. Run with any
python:
    python packaging/tui/tests/test_two_worlds.py
Exits 0 on byte-identical, 1 with a diff otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

# the probe covers the non-interactive contract: the keycode constants, the
# 80x24 default size of a piped stdout, and key decoding off a piped stdin -
# printable ascii as itself, the arrow escape sequences as 1000-1003, enter
# as 1004, eof as -1. `_COMPILED` is excluded by construction: it is the one
# answer the two worlds must NOT agree on.
PROBE = """import tui

print(tui.width())
print(tui.height())
print(tui.K_UP, tui.K_DOWN, tui.K_RIGHT, tui.K_LEFT, tui.K_ENTER, tui.K_ESC, tui.K_EOF)
print(tui.read_key())
print(tui.read_key())
print(tui.read_key())
print(tui.read_key())
print(tui.read_key())
"""

KEYINPUT = b"a\x1b[A\n"


def main() -> int:
    work = tempfile.mkdtemp(prefix="tui-")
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
        print("compile failed:", proc.stderr.decode()[-600:])
        return 1
    print("compile: PASS")

    proc = subprocess.run([binary], capture_output=True, timeout=60, input=KEYINPUT)
    compiled = proc.stdout
    if proc.returncode != 0:
        print("compiled run failed:", proc.stderr.decode()[-300:])
        return 1

    env["PYTHONPATH"] = prog
    proc = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")],
        capture_output=True,
        timeout=60,
        input=KEYINPUT,
        env=env,
    )
    interpreted = proc.stdout
    if proc.returncode != 0:
        print("interpreted run failed:", proc.stderr.decode()[-300:])
        return 1

    if compiled != interpreted:
        print("outputs differ:")
        print("compiled:  ", compiled)
        print("interpreted:", interpreted)
        return 1
    print("two-worlds byte-identical: PASS")
    print(compiled.decode(), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
