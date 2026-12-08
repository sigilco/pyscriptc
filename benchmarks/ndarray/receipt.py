"""The pyscriptc_ndarray perf receipt (issue #496, M1 acceptance).

The receipt carries two lanes per side and the two mean different things:

- **Process wall** — the whole subprocess (launch, interpreter start,
  imports, runtime init, the workload, teardown). Never read this as an
  arithmetic comparison: on this lane the compiled program's advantage is
  mostly launch cost, not array math.
- **In-process arithmetic** — `time.perf_counter()` printed by each workload
  around the arithmetic loop only. This is the arithmetic receipt, and the
  number a reader may compare against a real NumPy benchmark. On this lane
  NumPy is faster than the pack; the receipt reports what it measures and
  makes no winning claim (decision 2026-11-28, the T3 numeric tier
  retrospective).

The workload: 1M float64 elements, ten iterations of an elementwise
multiply and an add plus a whole-array sum. The compiled program runs
the pyscriptc_ndarray pack; the CPython lanes run real numpy and a
plain list[float] loop on the same machine.

    uv run python -m benchmarks.ndarray.receipt

Prints the process walls, the in-process arithmetic times and the factors,
and exits 1 when the compiled program does not clear the process-lane bars
that the M1 acceptance named (launch-dominant; not an arithmetic claim).
The numbers are machine-dependent; the receipt records the run's numbers
in the milestone description.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from benchmarks.harness import measure_command

ROOT = Path(__file__).resolve().parents[2]

COMPILED_SRC = """import time

import pyscriptc_ndarray as np

start = time.perf_counter()


def run() -> float:
    a = np.arange(0.0, 1000000.0, 1.0)
    b = a * 1.5
    c = b + a
    total = 0.0
    i = 0
    while i < 10:
        c = c * 1.0000001
        total = total + c.sum()
        i = i + 1
    return total


result = run()
elapsed = time.perf_counter() - start
print(f"{elapsed:.6f}")
print(result)
"""

NUMPY_SRC = """import time

import numpy as np

start = time.perf_counter()
a = np.arange(0.0, 1000000.0, 1.0)
b = a * 1.5
c = b + a
total = 0.0
for i in range(10):
    c = c * 1.0000001
    total = total + c.sum()
elapsed = time.perf_counter() - start
print(f"{elapsed:.6f}")
print(total)
"""

LIST_SRC = """import time


def run() -> float:
    a = [float(i) for i in range(1000000)]
    c = [x * 1.5 + x for x in a]
    total = 0.0
    for i in range(10):
        c = [x * 1.0000001 for x in c]
        total = total + sum(c)
    return total


start = time.perf_counter()
result = run()
elapsed = time.perf_counter() - start
print(f"{elapsed:.6f}")
print(result)
"""


def _run(command: list[str], cwd: Path) -> tuple[float, float, float]:
    """(process wall, in-process arithmetic time, peak RSS kb) of one run."""
    del cwd  # the sampler owns the subprocess; every path here is absolute
    sample = measure_command(command)
    if sample.returncode != 0:
        raise subprocess.CalledProcessError(sample.returncode, command, sample.stdout, sample.stderr)
    wall = sample.elapsed_ms / 1000.0
    inner = float(sample.stdout.splitlines()[0])
    return wall, inner, float(sample.rss_kb)


def _best(command: list[str], cwd: Path, repeats: int = 3) -> tuple[float, float, float]:
    """The fastest of `repeats` runs: (process wall, in-process arithmetic, peak RSS kb)."""
    return min((_run(command, cwd) for _ in range(repeats)), key=lambda pair: pair[0])


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = work / "bench.py"
        source.write_text(COMPILED_SRC, encoding="utf-8")
        binary = work / "bench"
        subprocess.run(
            [sys.executable, "-m", "pyscriptc", "compile", str(source), "--emit", "bin", "-o", str(binary)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        compiled = _best([str(binary)], work)

        numpy_py = work / "bench_numpy.py"
        numpy_py.write_text(NUMPY_SRC, encoding="utf-8")
        numpy = _best([sys.executable, str(numpy_py)], work)

        list_py = work / "bench_list.py"
        list_py.write_text(LIST_SRC, encoding="utf-8")
        floor = _best([sys.executable, str(list_py)], work)

    print("process wall (launch + imports + runtime init + the workload; NOT an arithmetic comparison):")
    print(f"  compiled: {compiled[0]:.3f}s  numpy: {numpy[0]:.3f}s  list floor: {floor[0]:.3f}s")
    print(f"  vs numpy: {numpy[0] / compiled[0]:.2f}x faster; vs list floor: {floor[0] / compiled[0]:.2f}x faster")
    print("peak RSS (the #1429 memory receipt; VmHWM of the whole process):")
    print(
        f"  compiled: {compiled[2] / 1024:.0f}MB  numpy: {numpy[2] / 1024:.0f}MB  list floor: {floor[2] / 1024:.0f}MB"
    )
    print(f"  vs numpy: {compiled[2] / max(numpy[2], 1e-9):.2f}x")
    print("in-process arithmetic (the arithmetic receipt; the number a NumPy benchmark compares against):")
    print(f"  compiled: {compiled[1]:.3f}s  numpy: {numpy[1]:.3f}s  list floor: {floor[1]:.3f}s")
    if compiled[1] < numpy[1]:
        print(f"  (the pack's arithmetic is {numpy[1] / compiled[1]:.2f}x faster than numpy's here)")
    else:
        print(f"  (numpy's arithmetic is {compiled[1] / numpy[1]:.2f}x faster than the pack's here)")
    if compiled[0] >= numpy[0]:
        print("FAIL: the compiled program does not beat numpy on the process wall", file=sys.stderr)
        return 1
    if compiled[0] >= floor[0]:
        print("FAIL: the compiled program does not clear the list floor on the process wall", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
