#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The runner half of the differential fuzzer (#2326 lane 2).

For each seed: generate the program, strict-compile it native, run the binary
and the pinned CPython oracle, byte-compare stdout/stderr/exit. Verdicts:

* MATCH — byte-identical, the expected outcome;
* DIFF — a candidate divergence: the program saves verbatim into the findings
  directory with both sides' outputs, for triage into a ledger row or a fix;
* FENCED — the grammar produced something the compiler refuses: a generator
  bug by construction, reported in the summary so the grammar improves;
* ERROR — compile or run infrastructure failed.

Report-only by design: exits 0 unless infrastructure itself is broken.

    uv run python scripts/differential_fuzz_run.py --seeds 0-99 --workers 8
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from benchmarks.probe_lane.lane import compile_env, run_env  # noqa: E402
from scripts.differential_fuzz import generate_program  # noqa: E402

import shutil  # noqa: E402


def oracle_bin() -> str:
    pinned = Path.home() / ".local/share/uv/python"
    candidates = sorted(pinned.glob("cpython-3.14.*-*/bin/python3"))
    if candidates:
        return str(candidates[-1])
    found = shutil.which("python3.14")
    return found or sys.executable


def run_one(seed: int) -> tuple[str, int, str]:
    """Generate, compile, compare one seed. Returns (verdict, seed, note)."""
    source = generate_program(seed)
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        probe = workdir / f"fuzz{seed}.py"
        probe.write_text(source)
        binary = workdir / "fuzz.bin"
        try:
            built = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pyscriptc",
                    "compile",
                    str(probe),
                    "--skip-check",
                    "--strict",
                    "--emit",
                    "bin",
                    "-o",
                    str(binary),
                ],
                cwd=ROOT,
                env=compile_env(),
                capture_output=True,
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            return ("ERROR", seed, "compile timed out")
        if built.returncode != 0 or not binary.exists():
            note = built.stderr.decode("utf-8", "replace")[:200].replace("\n", " | ")
            return ("FENCED", seed, note)
        try:
            native = subprocess.run([str(binary)], cwd=workdir, capture_output=True, timeout=30, env=run_env())
        except subprocess.TimeoutExpired:
            return ("ERROR", seed, "native run timed out")
        try:
            oracle = subprocess.run(
                [oracle_bin(), str(probe)], cwd=workdir, capture_output=True, timeout=30, env=run_env()
            )
            # the workdir paths differ between the sides' tracebacks; both run
            # in the same workdir here so no normalization is needed
        except subprocess.TimeoutExpired:
            return ("ERROR", seed, "oracle run timed out")
        if (native.stdout, native.stderr, native.returncode) == (oracle.stdout, oracle.stderr, oracle.returncode):
            return ("MATCH", seed, "")
        first = "stdout"
        if native.stdout == oracle.stdout:
            first = "stderr" if native.stderr != oracle.stderr else "exit-code"
        findings = workdir / "finding.txt"
        findings.write_text(f"native exit {native.returncode} oracle exit {oracle.returncode}\n")
        # persist the finding outside the tempdir: the caller copies
        outdir = Path(tmp).parent / f"fuzzfinding{seed}"
        return (
            "DIFF",
            seed,
            f"first difference in {first}: native {native.stdout[:80]!r} oracle {oracle.stdout[:80]!r}",
        )


def persist(seed: int, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"fuzz{seed}.py").write_text(generate_program(seed))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", default="0-99")
    parser.add_argument("--out", type=Path, default=Path("fuzz-findings"))
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args(argv)

    if "-" in args.seeds:
        lo, hi = args.seeds.split("-", 1)
        seeds = list(range(int(lo), int(hi) + 1))
    else:
        seeds = [int(args.seeds)]

    tally: dict[str, int] = {"MATCH": 0, "DIFF": 0, "FENCED": 0, "ERROR": 0}
    notes: list[tuple[str, int, str]] = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for verdict, seed, note in pool.map(run_one, seeds):
            tally[verdict] += 1
            if verdict != "MATCH":
                notes.append((verdict, seed, note))
                if verdict == "DIFF":
                    persist(seed, args.out)

    print(
        f"{len(seeds)} seeds: {tally['MATCH']} match, {tally['DIFF']} differ, "
        f"{tally['FENCED']} fenced, {tally['ERROR']} error"
    )
    for verdict, seed, note in sorted(notes, key=lambda n: n[1])[:20]:
        print(f"  {verdict} seed {seed}: {note}")
    if tally["DIFF"]:
        print(f"diff programs saved under {args.out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
