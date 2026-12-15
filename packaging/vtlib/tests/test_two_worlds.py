"""vtlib two-world receipt: the compiled binary replays the same escape
session byte-identically to the interpreted package. Run with any python:
    python packaging/vtlib/tests/test_two_worlds.py
Exits 0 on byte-identical, 1 with a diff otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

PROBE = """from vtlib import Parser, Terminal


def run() -> None:
    t: Terminal = Terminal(80, 24, 40)
    p: Parser = Parser(t)
    # a session covering: plain text, SGR color+reset, CUP positioning,
    # scrolling past the bottom margin, insert mode, erase-in-line,
    # wide glyphs, OSC title, margins with origin mode
    p.feed("first line\\r\\n")
    p.feed("\\x1b[1;31mred text\\x1b[0m plain\\r\\n")
    p.feed("\\x1b[5;10Hpositioned")
    p.feed("\\x1b]2;a title\\x07")
    p.feed("\\x1b[10;1H\\x1b[4hins\\x1b[4l\\r\\n")
    for i in range(30):
        p.feed("scroll row " + str(i) + "\\r\\n")
    p.feed("\\u4e2d\\u6587 wide\\r\\n")
    p.feed("trailer\\x1b[3D\\x1b[K")
    print(t.title)
    for y in range(24):
        line = t.line_text(y)
        if line:
            print(str(y) + ":" + line)
    print("cursor", t.cursor_x, t.cursor_y)
    print("scrollback", t.scrollback_rows())
    for r in range(t.scrollback_rows()):
        line = t.scrollback_text(r)
        if line:
            print("sb" + str(r) + ":" + line)
    if t.scrollback_rows() > 0:
        c = t.scrollback_cell(0, 0)
        print("sb0cell", c.data, c.fg)
    rows = t.dirty_rows()
    print("dirty-window", len(rows))


run()
"""


def main() -> int:
    work = tempfile.mkdtemp(prefix="vtlib-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "vtlib"), os.path.join(prog, "vtlib"))
    # the embedded tables are data the compile needs; drop only caches
    for root, dirs, _files in os.walk(os.path.join(prog, "vtlib")):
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
    proc = subprocess.run(
        [compiler, "-m", "pyscriptc", "compile", prog, "--skip-check", "--emit", "bin", "-o", binary],
        capture_output=True,
        timeout=900,
    )
    if proc.returncode != 0:
        print("compile failed:", proc.stderr.decode()[-600:])
        return 1
    print("compile: PASS")

    proc = subprocess.run([binary], capture_output=True, timeout=60)
    compiled = proc.stdout
    if proc.returncode != 0:
        print("compiled run failed:", proc.stderr.decode()[-300:])
        return 1

    env = dict(os.environ)
    env["PYTHONPATH"] = here
    proc = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")],
        capture_output=True,
        timeout=60,
        env=env,
    )
    interp = proc.stdout
    if compiled != interp:
        print("DIVERGED")
        print("compiled:", repr(compiled[:300]))
        print("interp:", repr(interp[:300]))
        return 1
    print("two worlds byte-identical: PASS")
    print("binary size:", os.path.getsize(binary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
