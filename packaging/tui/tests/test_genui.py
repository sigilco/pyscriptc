"""tui.genui receipt: a json-render spec parses through the typed parse,
assembles, renders through the catalog, and the emission is byte-identical
compiled and interpreted; the stream assembler reassembles specs split at
any chunk boundary. Run with any python:
    python packaging/tui/tests/test_genui.py
Exits 0 on pass, 1 with a diff otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

from _native import compile_native_failure

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))
sys.path.insert(0, os.path.join(repo, "packaging", "vtlib"))
sys.path.insert(0, here)
sys.path.insert(0, os.path.join(repo, "src"))

PROBE = """import tui.screen as screen
import tui.genui as genui

SPEC = '{"elements": [' \\
    '{"id": "root", "type": "box", "parent": "", "props": ' \
    '[{"key": "title", "value": "dashboard"}, {"key": "pad", "value": "1"}]},' \\
    '{"id": "t1", "type": "text", "parent": "root", "props": [{"key": "text", "value": "hello genui"}]},' \\
    '{"id": "p1", "type": "progress", "parent": "root", "props": [{"key": "percent", "value": "65"}]},' \\
    '{"id": "m1", "type": "menu", "parent": "root", "props": ' \
    '[{"key": "items", "value": "alpha,beta,gamma"}, {"key": "selected", "value": "1"},' \
    ' {"key": "height", "value": "3"}]}' \\
    ']}'

doc = genui.parse_spec(SPEC)
tree = genui.assemble(doc)
print(len(tree.roots), len(tree.ids))
scr = screen.Screen(40, 10)
catalog = genui.default_catalog()
used = genui.render(tree, catalog, scr, 0, 0, 40)
print("rows used:", used)
print(repr(scr.diff()))

# unknown types render their children without chrome (forward-compatible)
SPEC2 = '{"elements": [' \\
    '{"id": "x", "type": "future-widget", "parent": "", "props": []},' \\
    '{"id": "y", "type": "text", "parent": "x", "props": [{"key": "text", "value": "nested"}]}' \\
    ']}'
t2 = genui.assemble(genui.parse_spec(SPEC2))
scr2 = screen.Screen(20, 4)
genui.render(t2, catalog, scr2, 0, 0, 20)
print(repr(scr2.diff()))

# stream assembly across awkward chunk boundaries
stream = genui.SpecStream()
half = len(SPEC) // 2
stream.feed(SPEC[:half])
print("partial:", repr(stream.next_doc()))
stream.feed(SPEC[half:])
doc2 = stream.next_doc()
print("complete len:", len(doc2))
d2 = genui.parse_spec(doc2)
print("reparse elements:", len(d2.elements))
print("buffer rest:", repr(stream.next_doc()))

# two concatenated documents come out one at a time
stream2 = genui.SpecStream()
stream2.feed(SPEC2 + SPEC2)
a = stream2.next_doc()
b = stream2.next_doc()
print("two docs:", len(a), len(b))
"""


def oracle_check() -> bool:
    import tui.genui as genui
    import tui.screen as screen
    from vtlib import Parser, Terminal

    spec = (
        '{"elements": ['
        '{"id": "root", "type": "box", "parent": "", "props": '
        '[{"key": "title", "value": "dash"}, {"key": "pad", "value": "1"}]},'
        '{"id": "t1", "type": "text", "parent": "root", "props": [{"key": "text", "value": "hello"}]}'
        "]}"
    )
    tree = genui.assemble(genui.parse_spec(spec))
    scr = screen.Screen(20, 4)
    genui.render(tree, genui.default_catalog(), scr, 0, 0, 20)
    t = Terminal(20, 4)
    p = Parser(t)
    p.feed(scr.diff())
    ok = True
    if "dash" not in t.line_text(0):
        print("oracle: title missing:", repr(t.line_text(0)))
        ok = False
    if "hello" not in t.line_text(1):
        print("oracle: child text missing:", repr(t.line_text(1)))
        ok = False
    return ok


def main() -> int:
    if not oracle_check():
        return 1
    print("genui vtlib oracle: PASS")

    work = tempfile.mkdtemp(prefix="tui-genui-")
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
    native_failure = compile_native_failure(binary)
    if native_failure:
        print(native_failure)
        return 1
    compiled = subprocess.run([binary], capture_output=True, timeout=60)
    env["PYTHONPATH"] = prog + os.pathsep + os.path.join(repo, "src")
    interpreted = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")], capture_output=True, timeout=60, env=env
    )
    if compiled.stdout != interpreted.stdout:
        print("outputs differ:")
        print("compiled:  ", compiled.stdout[:400])
        print("interpreted:", interpreted.stdout[:400])
        return 1
    print("genui two-worlds byte-identical: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
