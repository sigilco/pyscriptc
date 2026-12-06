#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Record the landing terminal demo and write src/data/terminalFrames.json.

The demo is a real run on this machine: a typed Python program sums squares
over 2,000,000 (the int64 ceiling for native ints; 5,000,000 overflows, a
known divergence), once under ``python`` and once as a pyscriptc binary.
Wall time and peak RSS come from ``/usr/bin/time -l`` on macOS (``-v`` on
Linux); the binary size comes from ``stat``. No number on the landing page
is typed by hand: the site renders whatever this script measures.

Run from the repo root: ``uv run python apps/web/scripts/terminal-frames.py``
"""

import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parents[1]
OUT = WEB / "src" / "data" / "terminalFrames.json"

SOURCE = """def sum_squares(n: int) -> int:
    total = 0
    i = 0
    while i < n:
        total += i * i
        i += 1
    return total


print(sum_squares(2_000_000))
"""

N = 2_000_000


def host_label() -> str:
    if sys.platform == "darwin":
        ver = platform.mac_ver()[0].split(".")
        return f"macOS {'.'.join(ver[:2])} {platform.machine()}"
    return f"{platform.system()} {platform.release()} {platform.machine()}"


def pyscriptc_version() -> str:
    out = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "--version"],
        capture_output=True,
        text=True,
        cwd=REPO,
        check=True,
    )
    return out.stdout.strip().split()[1] if out.stdout.strip() else "unknown"


def python_cmd() -> list[str]:
    for name in ("python", "python3"):
        path = shutil.which(name)
        if path:
            return [path]
    return [sys.executable]


def python_version(cmd: list[str]) -> str:
    out = subprocess.run([*cmd, "--version"], capture_output=True, text=True)
    return (out.stdout or out.stderr).strip().removeprefix("Python ")


def time_cmd(cmd: list[str], cwd: Path, runs: int = 3) -> tuple[float, int, str]:
    """Run cmd under the platform time tool, best of `runs` by wall time.

    Returns (wall_s, peak_bytes, stdout) of the fastest run.
    """
    if sys.platform == "darwin":
        argv = ["/usr/bin/time", "-l", *cmd]
    else:
        argv = ["/usr/bin/time", "-v", *cmd]
    best = None
    for _ in range(runs):
        proc = subprocess.run(argv, capture_output=True, text=True, cwd=cwd)
        err = proc.stderr
        if proc.returncode != 0:
            raise RuntimeError(f"{cmd} failed ({proc.returncode}): {proc.stderr[-500:]}")
        real = re.search(r"([\d.]+)\s+real", err)
        if sys.platform == "darwin":
            rss = re.search(r"(\d+)\s+maximum resident set size", err)
            peak = int(rss.group(1)) if rss else 0
        else:
            rss = re.search(r"Maximum resident set size \(kbytes\):\s+(\d+)", err)
            peak = int(rss.group(1)) * 1024 if rss else 0
        wall = float(real.group(1)) if real else 0.0
        if best is None or wall < best[0]:
            best = (wall, peak, proc.stdout)
    return best


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="pysc-term-frames-"))
    src = work / "sum_squares.py"
    src.write_text(SOURCE)

    py = python_cmd()
    py_wall, py_peak, py_out = time_cmd([*py, "sum_squares.py"], work)
    py_version = python_version(py)
    py_name = Path(py[0]).name

    bin_name = "sum_squares"
    t0 = time.perf_counter()
    comp = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            src.name,
            "--emit",
            "bin",
            "-o",
            bin_name,
        ],
        capture_output=True,
        text=True,
        cwd=work,
    )
    compile_wall = time.perf_counter() - t0
    if comp.returncode != 0:
        raise RuntimeError(f"pyscriptc compile failed: {comp.stderr[-800:]}")
    compile_out = comp.stdout.strip().splitlines()[-1] if comp.stdout.strip() else bin_name

    nat_wall, nat_peak, nat_out = time_cmd([f"./{bin_name}"], work)
    bin_bytes = (work / bin_name).stat().st_size

    frames = {
        "version": 1,
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "label": host_label(),
            "python": py_version,
            "pyscriptc": pyscriptc_version(),
        },
        "fileName": src.name,
        "binaryName": bin_name,
        "n": N,
        "source": SOURCE,
        "commands": {
            "vim": f"vim {src.name}",
            "python": f"{py_name} {src.name}",
            "compile": f"pyscriptc compile {src.name} --emit bin -o {bin_name}",
            "run": f"./{bin_name}",
        },
        "compile": {"wallS": round(compile_wall, 2), "output": compile_out},
        "pythonRun": {
            "wallS": round(py_wall, 3),
            "peakBytes": py_peak,
            "output": py_out.strip().splitlines()[-1] if py_out.strip() else "",
        },
        "nativeRun": {
            "wallS": round(nat_wall, 3),
            "peakBytes": nat_peak,
            "output": nat_out.strip().splitlines()[-1] if nat_out.strip() else "",
        },
        "sizes": {"scriptBytes": len(SOURCE.encode()), "binaryBytes": bin_bytes},
    }
    OUT.write_text(json.dumps(frames, indent=2) + "\n")
    print(f"wrote {OUT}")
    print(json.dumps({k: frames[k] for k in ("pythonRun", "nativeRun", "sizes", "compile")}, indent=2))


if __name__ == "__main__":
    main()
