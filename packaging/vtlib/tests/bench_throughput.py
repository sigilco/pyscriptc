# SPDX-License-Identifier: Apache-2.0
"""Reproduce the vtlib/xterm throughput comparison from VERDICT.md.

Builds three deterministic corpora, compiles a small vtlib feed harness,
then measures compiled, interpreted, and optionally xterm/headless rates.
The xterm comparison needs ``--xterm-module`` pointing at an installed
``@xterm/headless`` package directory and a node executable on PATH.
"""

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
repo = os.path.abspath(os.path.join(here, "..", ".."))

PROBE = r'''import sys
import time

from vtlib import Parser, Terminal


def run() -> None:
    fh = open(sys.argv[1], "rb")
    raw: bytes = fh.read()
    fh.close()
    data: str = raw.decode("utf-8")
    t: Terminal = Terminal(80, 24, 1000)
    p: Parser = Parser(t)
    start: float = time.perf_counter()
    pos: int = 0
    n: int = len(data)
    while pos < n:
        end: int = pos + 65536
        if end > n:
            end = n
        p.feed(data[pos:end])
        pos = end
    elapsed: float = time.perf_counter() - start
    print("rate", len(raw) / elapsed / 1000000.0)
    print("check", t.scrollback_rows())


run()
'''

XTERM = r'''const fs = require('fs');
const { Terminal } = require(process.argv[2]);
const data = fs.readFileSync(process.argv[3], 'utf8');
const term = new Terminal({ cols: 80, rows: 24, scrollback: 1000, allowProposedApi: true });
const start = performance.now();
term.write(data, () => {
  const elapsed = (performance.now() - start) / 1000;
  console.log('rate', Buffer.byteLength(data) / elapsed / 1e6);
  term.dispose();
});
'''


def write_corpora(root: str) -> dict[str, str]:
    dense_unit = "".join(f"\x1b[{31 + (i % 6)};1mX\x1b[0m\x1b[1D" for i in range(8))
    long_row = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu\n" * 1000
    scroll_unit = "".join(
        f"\x1b[1;31mrow {i:05d} alpha beta gamma delta epsilon\x1b[0m\r\n" for i in range(12000)
    )
    blobs = {
        "dense": dense_unit * 60000,
        "long": long_row * 80,
        "scroll": scroll_unit * 100,
    }
    out: dict[str, str] = {}
    for name, text in blobs.items():
        path = os.path.join(root, name + ".esc")
        with open(path, "wb") as fh:
            fh.write(text.encode("ascii"))
        out[name] = path
    return out


def compile_probe(root: str, compiler: str) -> str:
    prog = os.path.join(root, "prog")
    os.makedirs(prog)
    shutil.copytree(os.path.join(here, "vtlib"), os.path.join(prog, "vtlib"))
    for base, dirs, _files in os.walk(os.path.join(prog, "vtlib")):
        for name in list(dirs):
            if name == "__pycache__":
                shutil.rmtree(os.path.join(base, name))
    with open(os.path.join(prog, "__main__.py"), "w") as fh:
        fh.write(PROBE)
    binary = os.path.join(root, "vtbench")
    cmd = [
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
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0:
        raise RuntimeError("compile failed: " + proc.stderr[-1000:])
    return binary


def rate_from(output: str) -> float:
    match = re.search(r"rate ([0-9.]+)", output)
    if match is None:
        raise RuntimeError("benchmark did not print a rate: " + output[-300:])
    return float(match.group(1))


def measure(cmd: list[str], reps: int, env: dict[str, str] | None = None) -> tuple[float, list[float]]:
    rates: list[float] = []
    for _ in range(reps):
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
        if proc.returncode != 0:
            raise RuntimeError("benchmark failed: " + proc.stderr[-500:])
        rates.append(rate_from(proc.stdout))
    return statistics.median(rates), rates


def default_compiler() -> str:
    candidates = (
        os.path.join(repo, ".venv", "bin", "python"),
        os.path.expanduser("~/repos/pyscriptc/.venv/bin/python"),
    )
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return sys.executable


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compiler", default=default_compiler())
    ap.add_argument("--reps", type=int, default=5)
    ap.add_argument("--xterm-module", default="")
    ap.add_argument("--node", default=shutil.which("node") or "node")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    root = tempfile.mkdtemp(prefix="vtlib-throughput-")
    corpora = write_corpora(root)
    binary = compile_probe(root, args.compiler)
    result: dict[str, dict[str, object]] = {}
    env = dict(os.environ)
    env["PYTHONPATH"] = here
    xterm_js = os.path.join(root, "xterm.js")
    with open(xterm_js, "w") as fh:
        fh.write(XTERM)
    for name, path in corpora.items():
        compiled, compiled_runs = measure([binary, path], args.reps)
        interpreted_cmd = [sys.executable, os.path.join(root, "prog", "__main__.py"), path]
        interpreted, interpreted_runs = measure(interpreted_cmd, args.reps, env)
        entry: dict[str, object] = {
            "bytes": os.path.getsize(path),
            "compiled": compiled,
            "compiledRuns": compiled_runs,
            "interpreted": interpreted,
            "interpretedRuns": interpreted_runs,
        }
        if args.xterm_module:
            xterm, xterm_runs = measure([args.node, xterm_js, args.xterm_module, path], args.reps)
            entry["xterm"] = xterm
            entry["xtermRuns"] = xterm_runs
            entry["ratio"] = compiled / xterm
        result[name] = entry
    print(json.dumps(result, indent=2, sort_keys=True))
    print("workdir", root)
    if not args.keep:
        shutil.rmtree(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
