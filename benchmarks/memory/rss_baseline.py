#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""RSS baseline harness for the memory-management rearchitecture (#2337).

The rearchitecture's core claim is measurable: a compiled program that
churns allocations today leaks every object, so resident memory grows
without bound where CPython's plateaus. This harness is the measurement
instrument every stage gate references — it compiles a churn probe,
runs it, samples /proc/<pid>/status VmRSS over the run, and reports the
growth curve of the native binary against the CPython oracle's.

Design-independent by construction: whatever the rc/ARC decisions, the
stage gates measure exactly this. The baseline numbers it records are
the "before" picture the rearchitecture's evidence compares against.

    uv run python benchmarks/memory/rss_baseline.py --probe str_churn
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent

PROBES: dict[str, str] = {
    # The dense-copy shape the threading microbenchmark used: strings are
    # the immutable-object hot path, and the churn is allocation without
    # any live-range extension - every iteration's objects are dead the
    # moment the next begins. 300k iterations is a few seconds natively.
    "str_churn": """def probe_main() -> None:
    total: int = 0
    for i in range(300000):
        s: str = "abc" + str(i % 100)
        total += len(s.upper().lower())
    print(total)


probe_main()
""",
    # Container churn: lists die each iteration.
    "list_churn": """def probe_main() -> None:
    total: int = 0
    for i in range(2000000):
        xs: list[int] = [i, i + 1, i + 2]
        xs.append(i * 2)
        total += len(xs) + xs[0] % 7
    print(total)


probe_main()
""",
}


def rss_kb(pid: int) -> int:
    try:
        with open(f"/proc/{pid}/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except FileNotFoundError:
        pass
    return 0


def measure(cmd: list[str]) -> tuple[list[int], int]:
    """Run cmd, sampling RSS every 20ms. Returns (samples_kb, peak_kb)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    samples: list[int] = []
    peak = 0
    while proc.poll() is None:
        cur = rss_kb(proc.pid)
        if cur:
            samples.append(cur)
            peak = max(peak, cur)
        time.sleep(0.005)
    cur = rss_kb(proc.pid)
    peak = max(peak, cur)
    return samples, peak


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--probe", choices=sorted(PROBES), default="str_churn")
    parser.add_argument("--keep", type=Path, help="keep the compiled binary here")
    args = parser.parse_args()

    src = PROBES[args.probe]
    with tempfile.TemporaryDirectory() as td:
        probe_py = Path(td) / "probe.py"
        probe_bin = Path(td) / "probe.bin"
        probe_py.write_text(src)
        compile_cmd = [
            "uv",
            "run",
            "python",
            "-m",
            "pyscriptc",
            "compile",
            str(probe_py),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(probe_bin),
            "--allow-host-libpython",
        ]
        build = subprocess.run(compile_cmd, cwd=ROOT, capture_output=True)
        if build.returncode != 0 or not probe_bin.exists():
            print(f"compile failed: {build.stderr.decode()[:300]}", file=sys.stderr)
            return 1
        native_samples, native_peak = measure([str(probe_bin)])
        oracle_samples, oracle_peak = measure([sys.executable, str(probe_py)])
        if args.keep:
            args.keep.parent.mkdir(parents=True, exist_ok=True)
            probe_bin.rename(args.keep)

    first = native_samples[0] if native_samples else 0
    print(f"probe: {args.probe}")
    print(f"native: first={first}K peak={native_peak}K samples={len(native_samples)}")
    print(f"oracle: peak={oracle_peak}K samples={len(oracle_samples)}")
    if native_peak and oracle_peak:
        print(f"native/oracle peak ratio: {native_peak / oracle_peak:.1f}x")
    growth = (native_peak / first) if first else 0.0
    print(f"native growth first->peak: {growth:.1f}x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
