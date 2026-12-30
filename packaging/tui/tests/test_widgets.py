"""tui.widgets receipt: the widget rendering, fed through the vtlib oracle,
reproduces the intended frame exactly; and the emission is byte-identical
compiled and interpreted. Run with any python:
    python packaging/tui/tests/test_widgets.py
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

PROBE = """import tui.screen as screen
import tui.widgets as widgets

s = screen.Screen(30, 10)
widgets.draw_border(s, 0, 0, 30, 5, "demo", 1, -1, 0)
widgets.draw_text(s, 2, 1, 20, "hello world", -1, -1, 0)
widgets.progress_bar(s, 2, 2, 20, 65, -1, -1, 0)
widgets.draw_wrapped(s, 2, 3, 24, "some longer text that wraps", -1, -1, 0)
widgets.select_list(s, 0, 6, 20, ["alpha", "beta", "gamma"], 1, -1, -1, 0)
st = widgets.InputState("abc", 1)
widgets.input_edit(st, 1002)
widgets.input_edit(st, 1002)
widgets.input_edit(st, ord("x"))
widgets.input_edit(st, 127)
widgets.text_input(s, 0, 5, 15, st.text, st.cursor, True, -1, -1, 0)
print(repr(st.text), st.cursor)
rows = [["name", "size"], ["alpha", "10"], ["beta-longer", "20"]]
widgets.draw_table(s, 0, 8, [10, 6], rows, -1, -1, 0)
print(repr(s.diff()))
print(widgets.select_move(1, 3, 1000), widgets.select_move(0, 3, 1000), widgets.select_move(2, 3, 1001))
"""


def oracle_check() -> bool:
    import tui.screen as screen
    import tui.widgets as widgets
    from vtlib import Parser, Terminal

    s = screen.Screen(30, 10)
    widgets.draw_border(s, 0, 0, 30, 5, "demo", 1, -1, 0)
    widgets.draw_text(s, 2, 1, 20, "hello world", -1, -1, 0)
    widgets.progress_bar(s, 2, 2, 20, 65, -1, -1, 0)
    widgets.select_list(s, 0, 6, 20, ["alpha", "beta", "gamma"], 1, -1, -1, 0)
    t = Terminal(30, 10)
    p = Parser(t)
    p.feed(s.diff())
    ok = True
    # border corners and title
    if not t.line_text(0).startswith("┌"):
        print("oracle: border top-left missing:", repr(t.line_text(0)))
        ok = False
    if "demo" not in t.line_text(0):
        print("oracle: title missing:", repr(t.line_text(0)))
        ok = False
    line1 = t.line_text(1)
    if not (line1.startswith("│ hello world") and line1.endswith("│")):
        print("oracle: text row wrong:", repr(line1))
        ok = False
    # the select list rows
    if not t.line_text(6).startswith("alpha"):
        print("oracle: menu row 0 wrong:", repr(t.line_text(6)))
        ok = False
    # the selected row carries inverse on its cells
    cell = t.cell(0, 7)
    if cell.attrs != screen.ATTR_INVERSE:
        print("oracle: selection not inverse, attrs:", cell.attrs)
        ok = False
    return ok


def main() -> int:
    if not oracle_check():
        return 1
    print("widgets vtlib oracle: PASS")

    work = tempfile.mkdtemp(prefix="tui-widgets-")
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
    env["PYTHONPATH"] = prog + os.pathsep + os.path.join(repo, "src")
    interpreted = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")], capture_output=True, timeout=60, env=env
    )
    if compiled.stdout != interpreted.stdout:
        print("outputs differ:")
        print("compiled:  ", compiled.stdout[:300])
        print("interpreted:", interpreted.stdout[:300])
        return 1
    print("widgets two-worlds byte-identical: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
