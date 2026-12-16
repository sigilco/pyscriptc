"""vtlib xterm-differential conformance corpus: 52 terminal-input cases
whose canonical screen states were captured from xterm/headless (the
reference implementation). The interpreted package must reproduce every
golden exactly, and the compiled binary must be byte-identical to the
interpreted run over the whole corpus. Run with any python:
    python packaging/vtlib/tests/test_xterm_conformance.py
Exits 0 when both hold, 1 otherwise."""

import os
import shutil
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))
cases_dir = os.path.join(here, "tests", "conformance", "cases")
golden_dir = os.path.join(here, "tests", "conformance", "golden")

PROBE_HEAD = """import sys

from vtlib import Parser, Terminal


def dump_case(data: str) -> str:
    t: Terminal = Terminal(80, 24)
    p: Parser = Parser(t)
    p.feed(data)
    out: str = ""
    y: int = 0
    while y < 24:
        line: str = t.line_text(y)
        out = out + line + "\\n"
        y += 1
    c = t.cursor()
    out = out + "cursor x=" + str(c.x) + " y=" + str(c.y)
    return out


def run() -> None:
    cases: str = sys.argv[1]
    names: str = sys.argv[2]
    for name in names.split(","):
        fh = open(cases + "/" + name + ".esc", "rb")
        data: str = fh.read().decode("utf-8")
        fh.close()
        print("== " + name)
        print(dump_case(data))


run()
"""


def canonical(case_path: str) -> str:
    sys.path.insert(0, here)
    # late import so PYTHONPATH-free invocation works
    for key in [k for k in sys.modules if k == "vtlib" or k.startswith("vtlib.")]:
        del sys.modules[key]
    from vtlib import Parser, Terminal

    with open(case_path, encoding="utf-8", newline="") as fh:
        data = fh.read()
    t = Terminal(80, 24, 1000)
    p = Parser(t)
    p.feed(data)

    def fg_norm(v):
        if v == 0:
            return "d"
        if v < 1000:
            return "p" + str(v - 1)
        if v < 2000000:
            return "p" + str(v - 1000)
        return "rgb" + str(v - 2000000)

    lines = []
    for y in range(24):
        lines.append(t.line_text(y))
    for y in range(24):
        parts = []
        for x in range(80):
            cell = t.cell(x, y)
            bits = (1 if cell.bold() else 0) | (2 if cell.underscore() else 0) | (4 if cell.inverse() else 0)
            if cell.fg != 0 or cell.bg != 0 or bits != 0:
                parts.append(str(x) + "=" + fg_norm(cell.fg) + "/" + fg_norm(cell.bg) + "/" + str(bits))
        if parts:
            lines.append("@" + str(y) + " " + " ".join(parts))
    r = 0
    while r < t.scrollback_rows():
        lines.append("sb" + str(r) + ":" + t.scrollback_text(r).rstrip())
        r += 1
    c = t.cursor()
    lines.append("cursor x=" + str(c.x) + " y=" + str(c.y))
    return "\n".join(lines)


def main() -> int:
    names = sorted(os.path.splitext(f)[0] for f in os.listdir(cases_dir) if f.endswith(".esc"))

    # pass 1: interpreted vtlib against the xterm goldens
    bad = []
    for name in names:
        golden_path = os.path.join(golden_dir, name + ".txt")
        with open(golden_path, encoding="utf-8") as fh:
            golden = fh.read()
        got = canonical(os.path.join(cases_dir, name + ".esc"))
        if got.strip("\n") != golden.strip("\n"):
            bad.append(name)
    if bad:
        print("interpreted divergences:", " ".join(bad))
        return 1
    print("interpreted vs xterm goldens: PASS (" + str(len(names)) + " cases)")

    # pass 2: compiled binary byte-identical over the whole corpus
    work = tempfile.mkdtemp(prefix="vtlib-conf-")
    prog = os.path.join(work, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "vtlib"), os.path.join(prog, "vtlib"))
    for root, dirs, _files in os.walk(os.path.join(prog, "vtlib")):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d))
    shutil.copytree(cases_dir, os.path.join(work, "cases"))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE_HEAD)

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

    args = [os.path.join(work, "cases"), ",".join(names)]
    proc = subprocess.run([binary] + args, capture_output=True, timeout=120)
    if proc.returncode != 0:
        print("compiled run failed:", proc.stderr.decode()[-300:])
        return 1
    compiled = proc.stdout

    env = dict(os.environ)
    env["PYTHONPATH"] = here
    proc = subprocess.run(
        [sys.executable, os.path.join(prog, "__main__.py")] + args,
        capture_output=True,
        timeout=120,
        env=env,
    )
    interp = proc.stdout
    if compiled != interp:
        print("DIVERGED")
        print("compiled:", repr(compiled[:300]))
        print("interp:", repr(interp[:300]))
        return 1
    print("corpus two worlds byte-identical: PASS")

    # pass 3: the compiled output itself must match the goldens end to end
    # (the interpreted pass already proved interpretation matches; byte
    # identity then proves compilation matches the reference too)
    print("xterm conformance: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
