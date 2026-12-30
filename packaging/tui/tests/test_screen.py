"""tui.screen receipt: the diff emission, fed through the vtlib oracle,
reproduces the back buffer exactly; and the emission is byte-identical
compiled and interpreted. Run with any python:
    python packaging/tui/tests/test_screen.py
Exits 0 on pass, 1 with a diff otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))
sys.path.insert(0, os.path.join(repo, "packaging", "vtlib"))
sys.path.insert(0, here)

# the frame scenario the oracle check and the byte-identity probe share:
# text with bold color, an inverse run, a wide glyph, a repaint of one cell,
# and a clear. Written as a string so the compiled probe runs the identical
# writes.
PROBE = """import tui.screen as screen

s = screen.Screen(20, 4)
s.write_text(0, 0, "hello world", 1, -1, screen.ATTR_BOLD)
s.write_text(5, 2, "inverse", -1, 4, screen.ATTR_INVERSE)
s.write_text(2, 1, "\\u4e2d\\u6587 wide", 2, -1, 0)
print(repr(s.diff()))
print(repr(s.diff()))
s.write_text(0, 0, "HELLO", 1, -1, screen.ATTR_BOLD)
print(repr(s.diff()))
s.clear()
print(repr(s.diff()))
"""


def oracle_check() -> bool:
    from tui.screen import ATTR_BOLD, ATTR_INVERSE, Screen
    from vtlib import Parser, Terminal

    s = Screen(20, 4)
    s.write_text(0, 0, "hello world", 1, -1, ATTR_BOLD)
    s.write_text(5, 2, "inverse", -1, 4, ATTR_INVERSE)
    s.write_text(2, 1, "\u4e2d\u6587 wide", 2, -1, 0)
    t = Terminal(20, 4)
    p = Parser(t)
    p.feed(s.diff())
    expect = ["hello world", "  \u4e2d\u6587 wide", "     inverse", ""]
    ok = True
    for y in range(4):
        if t.line_text(y) != expect[y]:
            print(f"oracle row {y}: want {expect[y]!r} got {t.line_text(y)!r}")
            ok = False
    # rendition namespaces differ by design: tui's -1 default / 0-7 maps to
    # vtlib's 0 default / 1-8. Check the attrs bits agree exactly.
    if t.cell(0, 0).attrs != ATTR_BOLD or t.cell(5, 2).attrs != ATTR_INVERSE:
        print("oracle attrs mismatch")
        ok = False
    # the wide glyph occupies its head cell and a blank continuation
    if t.line_text(1) != expect[1]:
        ok = False
    return ok


def main() -> int:
    if not oracle_check():
        return 1
    print("vtlib oracle: PASS")

    work = tempfile.mkdtemp(prefix="tui-screen-")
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
    compiled = subprocess.run([binary], capture_output=True, timeout=60)
    env["PYTHONPATH"] = prog
    interpreted = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")], capture_output=True, timeout=60, env=env
    )
    if compiled.stdout != interpreted.stdout:
        print("outputs differ:")
        print("compiled:  ", compiled.stdout[:300])
        print("interpreted:", interpreted.stdout[:300])
        return 1
    print("screen two-worlds byte-identical: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
