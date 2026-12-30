#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the small release perf smoke and write its result for the release bar.

The workflow owns the workload list, sample count and timeout through
PERF_SMOKE_WORKLOADS, PERF_SMOKE_RUNS and PERF_SMOKE_TIMEOUT_SECONDS. A missing
host reference is a clean skip: the bar shows the smoke as manual instead of
failing a release for a missing artifact.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE = ROOT / "benchmarks" / "baseline" / "reference.json"
DEFAULT_WORKLOADS = "dict-64k,set-20k,json-64k,copyfile-128mb,sha256-8k,sum-squares,json-roundtrip"


def write_result(path: Path, status: str, detail: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": status, "detail": detail}, indent=2) + "\n", encoding="utf-8")


def _clean_detail(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if "reference check failed:" in lines:
        index = lines.index("reference check failed:")
        head, *tail = lines[index : index + 4]
        if tail:
            head = head + " " + tail[0]
            tail = tail[1:]
        lines = [head, *tail]
    elif "within reference" in " ".join(lines):
        lines = [line for line in lines if "within reference" in line]
    else:
        lines = lines[-3:]
    detail = " ; ".join(lines) or "no output"
    return detail.replace("|", "/")[:500]


def smoke_command(reference: Path, workloads: str, runs: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "benchmarks.baseline.run",
        "--check",
        str(reference),
        "--workloads",
        workloads,
        "--runs",
        str(runs),
    ]


def run_smoke(reference: Path, out: Path, env: dict[str, str] | None = None) -> int:
    e = os.environ if env is None else env
    workloads = e.get("PERF_SMOKE_WORKLOADS", DEFAULT_WORKLOADS)
    runs = int(e.get("PERF_SMOKE_RUNS", "2"))
    timeout = int(e.get("PERF_SMOKE_TIMEOUT_SECONDS", "600"))
    command = smoke_command(reference, workloads, runs)
    try:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        detail = f"perf smoke timed out after {timeout}s"
        if exc.stdout or exc.stderr:
            detail += ": " + _clean_detail((exc.stdout or "") + (exc.stderr or ""))
        write_result(out, "fail", detail)
        print(detail, file=sys.stderr)
        return 1
    output = completed.stdout + completed.stderr
    detail = _clean_detail(output)
    if completed.returncode == 0:
        write_result(out, "pass", detail)
        print(detail)
        return 0
    write_result(out, "fail", detail)
    print(detail, file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the release perf smoke.")
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.reference.exists():
        detail = f"reference file absent at {args.reference}; perf smoke skipped"
        write_result(args.out, "manual", detail)
        print(detail)
        return 0
    return run_smoke(args.reference, args.out)


if __name__ == "__main__":
    sys.exit(main())
