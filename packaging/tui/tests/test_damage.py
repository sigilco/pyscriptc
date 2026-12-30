# SPDX-License-Identifier: Apache-2.0
"""tui.screen damage receipt: packed-cell dirty spans, width policy and
scroll-band emission. The scroll streams are fed through the vtlib oracle,
and the same probe is byte-identical compiled and interpreted. Run with
    python packaging/tui/tests/test_damage.py
Exits 0 on pass, 1 otherwise."""

import os
import random
import shutil
import subprocess
import sys
import tempfile

from _native import compile_native_failure

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))
sys.path.insert(0, os.path.join(repo, "packaging", "vtlib"))
sys.path.insert(0, here)

PROBE = r"""import tui.screen as screen

s = screen.Screen(10, 3)
print(repr(s.diff()))
s.write(2, 1, "x", -1, -1, 0)
print(s.dirty_lo[0], s.dirty_hi[0], s.dirty_lo[1], s.dirty_hi[1], s.dirty_lo[2], s.dirty_hi[2])
print(repr(s.diff()))
print(s.dirty_lo[1], s.dirty_hi[1])

w = screen.Screen(6, 1)
w.write_text(0, 0, "e\u0301\u4e2d", -1, -1, 0)
print(repr(w.cell_text(0, 0)), repr(w.cell_text(1, 0)), repr(w.cell_text(2, 0)))
print(repr(w.diff()))
w.write(2, 0, "z", -1, -1, 0)
print(repr(w.cell_text(1, 0)), repr(w.cell_text(2, 0)))
print(repr(w.diff()))

edge = screen.Screen(3, 1)
edge.write(2, 0, "\u4e2d", -1, -1, 0)
edge.write_text(0, 0, "a\x01b", -1, -1, 0)
print(repr(edge.diff()))

sc = screen.Screen(10, 5)
y: int = 0
while y < 5:
    sc.write_text(0, y, "row" + str(y), -1, -1, 0)
    y += 1
print(repr(sc.diff()))
y = 0
while y < 4:
    sc.write_text(0, y, "row" + str(y + 1), -1, -1, 0)
    y += 1
sc.write_text(0, 4, "new!", -1, -1, 0)
print(repr(sc.diff()))
"""


def unit_checks() -> bool:
    from tui.screen import Screen

    ok = True
    s = Screen(10, 3)
    if s.diff() != "":
        print("initial blank frame emitted bytes")
        ok = False
    s.write(2, 1, "x", -1, -1, 0)
    if s.dirty_lo[1] != 2 or s.dirty_hi[1] != 2 or s.dirty_hi[0] != -1 or s.dirty_hi[2] != -1:
        print("dirty span wrong", s.dirty_lo, s.dirty_hi)
        ok = False
    if s.diff() != "\x1b[2;3H\x1b[0mx":
        print("single-cell damage emission wrong")
        ok = False
    if s.dirty_hi[1] != -1:
        print("dirty span not committed")
        ok = False

    w = Screen(6, 1)
    w.write_text(0, 0, "e\u0301\u4e2d", -1, -1, 0)
    if w.cell_text(0, 0) != "e\u0301" or w.cell_text(1, 0) != "\u4e2d" or w.cell_text(2, 0) != "":
        print("width policy cells wrong", [repr(w.cell_text(x, 0)) for x in range(4)])
        ok = False
    edge = Screen(3, 1)
    edge.write(2, 0, "\u4e2d", -1, -1, 0)
    if edge.diff() != "":
        print("edge-straddling wide glyph was emitted")
        ok = False
    if not ok:
        return False
    print("packed damage and width policy: PASS")
    return True


def oracle_scroll() -> bool:
    from tui.screen import Screen
    from vtlib import Parser, Terminal

    ok = True
    for direction in ("up", "down"):
        s = Screen(10, 5)
        for y in range(5):
            s.write_text(0, y, "row" + str(y), -1, -1, 0)
        first = s.diff()
        if direction == "up":
            for y in range(4):
                s.write_text(0, y, "row" + str(y + 1), -1, -1, 0)
            s.write_text(0, 4, "new!", -1, -1, 0)
            expect = ["row1", "row2", "row3", "row4", "new!"]
            want_op = "\x1b[1S"
        else:
            for y in range(1, 5):
                s.write_text(0, y, "row" + str(y - 1), -1, -1, 0)
            s.write_text(0, 0, "new!", -1, -1, 0)
            expect = ["new!", "row0", "row1", "row2", "row3"]
            want_op = "\x1b[1T"
        second = s.diff()
        if want_op not in second or "\x1b[1;5r" not in second:
            print(direction, "scroll band was not emitted", repr(second))
            ok = False
        t = Terminal(10, 5)
        p = Parser(t)
        p.feed(first)
        p.feed(second)
        for y in range(5):
            if t.line_text(y) != expect[y]:
                print(direction, "oracle row", y, "want", repr(expect[y]), "got", repr(t.line_text(y)))
                ok = False
    if not ok:
        return False

    # Deterministic randomized scroll/damage replay. The oracle sees only
    # the emitted stream, so CSI S/T scroll mirroring mistakes surface as
    # row-text divergence here.
    random.seed(12345)
    for trial in range(10):
        s = Screen(30, 8)
        t = Terminal(30, 8)
        p = Parser(t)
        rows = ["" for _ in range(8)]
        for step in range(100):
            if step % 10 == 9:
                rows = rows[1:] + ["n" + str(trial) + "_" + str(step) + "x" * random.randrange(10)]
                for y, row_text in enumerate(rows):
                    s.write_text(0, y, row_text, -1, -1, 0)
            else:
                y = random.randrange(8)
                x = random.randrange(20)
                n = random.randrange(1, 15)
                text = "".join(chr(random.randrange(33, 127)) for _ in range(n))
                old = rows[y]
                rows[y] = (old[:x] + text + old[x + len(text) :])[:30]
                s.write_text(x, y, text, -1, -1, 0)
            p.feed(s.diff())
            for y in range(8):
                want = "".join(s.bchars[y * s.cols + x] for x in range(s.cols)).rstrip()
                if t.line_text(y) != want:
                    print("random oracle row", y, "want", repr(want), "got", repr(t.line_text(y)))
                    return False
    print("scroll-band vtlib oracle: PASS")
    return True


def two_worlds() -> bool:
    work = tempfile.mkdtemp(prefix="tui-damage-")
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
        return False
    native_failure = compile_native_failure(binary)
    if native_failure:
        print(native_failure)
        return False
    compiled = subprocess.run([binary], capture_output=True, timeout=60)
    env["PYTHONPATH"] = prog
    interpreted = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")], capture_output=True, timeout=60, env=env
    )
    if compiled.returncode != 0 or interpreted.returncode != 0:
        print("probe exit failed", compiled.returncode, interpreted.returncode)
        print(compiled.stderr.decode()[-500:])
        print(interpreted.stderr.decode()[-500:])
        return False
    if compiled.stdout != interpreted.stdout:
        print("outputs differ:")
        print("compiled:  ", compiled.stdout[:500])
        print("interpreted:", interpreted.stdout[:500])
        return False
    print("damage two-worlds byte-identical: PASS")
    return True


def main() -> int:
    if not unit_checks():
        return 1
    if not oracle_scroll():
        return 1
    if not two_worlds():
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
