# SPDX-License-Identifier: Apache-2.0
"""wasm32-wasi output-perf lane: native vs wasm vs CPython, report-only.

Every workload in the baseline selection is compiled twice: the native
target and ``wasm32-wasi-musl``, and the wasm binary runs under wasmtime.
The byte-exactness gate is the baseline's: wasmtime stdout, native stdout
and the CPython oracle must agree before a row measures. Peak RSS is not
reported; a wasmtime process is dominated by the runtime, not the program,
so binary size in bytes takes its place. Report-only: no reference file,
no ratio gate; the rows are recorded per release next to the baseline's.

  uv run python -m benchmarks.baseline.wasmlane --runs 5 --json wasm-out.json

Requires ``wasmtime`` (>= v50, exceptions proposal) on PATH; WASMTIME
overrides the binary. Workloads that fail the wasm compile record a
``wasm-compile-error`` row instead of failing the lane: the lane measures
the wasm-target coverage frontier as much as the performance.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmarks.harness import (
    compile_call,
    cpython_stdout,
    geomean,
    measure_command,
    median,
    oracle_command,
    repo_root,
)

HERE = Path(__file__).resolve().parent
CATALOG = repo_root() / "benchmarks" / "runtime" / "workloads.json"
WASM_TARGET = "wasm32-wasi-musl"


def _tail(text: str | None, lines: int = 6) -> str:
    if not text:
        return ""
    tail = text.strip().splitlines()[-lines:]
    return "\n".join(tail)


def _names(given: str | None, default: list[str]) -> list[str]:
    if not given:
        return list(default)
    return [name.strip() for name in given.split(",") if name.strip()]


def _select(catalog: list[dict[str, Any]], names: list[str]) -> list[dict[str, Any]]:
    by_name = {workload["name"]: workload for workload in catalog}
    missing = [name for name in names if name not in by_name]
    if missing:
        raise SystemExit(f"unknown workload(s): {', '.join(missing)}")
    return [by_name[name] for name in names]


def _run_workload(work: Path, workload: dict[str, Any], runs: int, wasmtime: str) -> dict[str, Any]:
    source = repo_root() / "benchmarks" / "runtime" / workload["entry"]
    native = work / f"{workload['name']}-native"
    row: dict[str, Any] = {
        "name": workload["name"],
        "group": workload.get("group", "kernel"),
        "module": workload.get("module", ""),
        "status": "error",
    }
    if workload.get("group") == "island":
        row["status"] = "skipped-island"
        row["detail"] = "the island tier needs libpython, which does not exist on wasi"
        return row

    compiled = compile_call(source, workload["call"], workload["args"], native)
    if compiled.returncode != 0:
        row["detail"] = _tail(compiled.stderr or compiled.stdout) or "native compile failed"
        return row

    wasm_out = work / f"{workload['name']}-wasm"
    started = time.perf_counter()
    compiled_wasm = compile_call(source, workload["call"], workload["args"], wasm_out, target=WASM_TARGET)
    row["wasm_compile_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    wasm_file = wasm_out.with_suffix(".wasm")
    if compiled_wasm.returncode != 0 or not wasm_file.exists():
        row["status"] = "wasm-compile-error"
        row["detail"] = _tail(compiled_wasm.stderr or compiled_wasm.stdout) or "wasm compile failed"
        return row

    oracle = cpython_stdout(source, workload["call"], workload["args"])
    if oracle.returncode != 0:
        row["status"] = "cpython-error"
        row["detail"] = _tail(oracle.stderr)
        return row

    # `--dir /` preopens the host root and `-S inherit-env` passes the
    # harness environment through, so filesystem and getenv workloads see
    # the same tree and variables the native and oracle runs see: WASI
    # capabilities are explicit, and without them every open() fails with
    # FileNotFoundError and getenv returns None no matter what the program
    # does (six of the first green lane run's rows). The harness runs
    # trusted compiled fixtures whose native rows already touch the same
    # paths, so the capability adds nothing the comparison does not already
    # assume. Workloads keyed on relative paths still mismatch because WASI
    # has no process cwd, and subprocess cannot run under WASI at all;
    # those keep their honest wasm-error.
    wasm_command = [wasmtime, "--dir", "/", "-S", "inherit-env", str(wasm_file)]
    native_command = [str(native)]
    cpython_command = oracle_command(source, workload["call"], workload["args"])

    probe = measure_command(wasm_command)
    if probe.returncode != 0 or probe.stdout != oracle.stdout:
        row["status"] = "mismatch" if probe.returncode == 0 else "wasm-error"
        row["detail"] = _tail(probe.stderr)
        return row
    probe_native = measure_command(native_command)
    if probe_native.returncode != 0 or probe_native.stdout != oracle.stdout:
        row["status"] = "mismatch" if probe_native.returncode == 0 else "native-error"
        row["detail"] = _tail(probe_native.stderr)
        return row
    measure_command(cpython_command)

    wasm_ms: list[float] = []
    native_ms: list[float] = []
    cpython_ms: list[float] = []
    for _ in range(runs):
        wasm = measure_command(wasm_command)
        nat = measure_command(native_command)
        cpy = measure_command(cpython_command)
        if wasm.returncode != 0 or wasm.stdout != oracle.stdout:
            row["status"] = "mismatch" if wasm.returncode == 0 else "wasm-error"
            return row
        if nat.returncode != 0 or nat.stdout != oracle.stdout:
            row["status"] = "mismatch" if nat.returncode == 0 else "native-error"
            return row
        wasm_ms.append(wasm.elapsed_ms)
        native_ms.append(nat.elapsed_ms)
        cpython_ms.append(cpy.elapsed_ms)

    wasm_median = median(wasm_ms)
    native_median = median(native_ms)
    cpython_median = median(cpython_ms)
    row.update(
        {
            "status": "ok",
            "wasm_median_ms": round(wasm_median, 3),
            "native_median_ms": round(native_median, 3),
            "cpython_median_ms": round(cpython_median, 3),
            "wasm_vs_native": round(wasm_median / max(native_median, 1e-9), 3),
            "wasm_vs_cpython": round(wasm_median / max(cpython_median, 1e-9), 3),
            "native_vs_cpython": round(native_median / max(cpython_median, 1e-9), 3),
            "wasm_bytes": wasm_file.stat().st_size,
            "native_bytes": native.stat().st_size,
        }
    )
    return row


def _print_row(row: dict[str, Any]) -> None:
    if row["status"] == "ok":
        print(
            f"{row['name']}: wasm {row['wasm_median_ms']:.1f}ms "
            f"({row['wasm_vs_native']:.2f}x native, {row['wasm_vs_cpython']:.2f}x cpython) "
            f"size {row['wasm_bytes'] // 1024}KiB wasm / {row['native_bytes'] // 1024}KiB native"
        )
    else:
        print(f"{row['name']}: {row['status']} {row.get('detail', '').splitlines()[:1]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="wasm32-wasi output-perf lane (report-only).")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--workloads", help="comma-separated workload names")
    parser.add_argument("--json", dest="json_path", help="write this run to a path")
    args = parser.parse_args(argv)
    if args.runs < 1:
        print("--runs must be at least 1", file=sys.stderr)
        return 2

    wasmtime = os.environ.get("WASMTIME") or shutil.which("wasmtime")
    if not wasmtime:
        print("wasmtime is not on PATH (need >= v50); the wasm lane cannot run", file=sys.stderr)
        return 2

    suite = json.loads((HERE / "suite.json").read_text(encoding="utf-8"))
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    names = _names(args.workloads, suite["workloads"])
    workloads = _select(catalog["workloads"], names)

    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="pyscriptc-wasmlane-") as tmp:
        work = Path(tmp)
        for workload in workloads:
            row = _run_workload(work, workload, args.runs, wasmtime)
            rows.append(row)
            _print_row(row)

    measured = [row for row in rows if row["status"] == "ok"]
    report: dict[str, Any] = {
        "schema": 1,
        "suite": "wasm",
        "generated": datetime.now(UTC).isoformat(),
        "target": WASM_TARGET,
        "runs": args.runs,
        "rows": rows,
        "measured": len(measured),
        "compile_errors": len([row for row in rows if row["status"] == "wasm-compile-error"]),
    }
    if measured:
        report["geomean_wasm_vs_native"] = round(geomean([row["wasm_vs_native"] for row in measured]), 3)
        report["geomean_wasm_vs_cpython"] = round(geomean([row["wasm_vs_cpython"] for row in measured]), 3)
        print(
            f"geomean over {len(measured)} workloads: "
            f"wasm/native {report['geomean_wasm_vs_native']:.2f}x, "
            f"wasm/cpython {report['geomean_wasm_vs_cpython']:.2f}x"
        )
    print(f"measured {len(measured)} of {len(rows)} workloads")
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
