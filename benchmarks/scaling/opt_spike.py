#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Optimization-regime spike for the numeric scaling probes (issue #373).

The spike never changes compiler defaults. It reruns this file as a small
shim around the compile CLI; the shim rewrites only the subprocess argv of
that one compile and salts the runtime-object cache key with the regime, so
an experiment cannot reuse an object built under different flags. The zig
runtime units keep `ReleaseSafe`: they are not C/LLVM `-O` inputs.

    uv run python benchmarks/scaling/opt_spike.py --out /tmp/opt-spike.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from benchmarks.harness import cpython_stdout, literal_args, measure_command, median

ROOT = Path(__file__).resolve().parents[2]
NUMERIC = ROOT / "benchmarks" / "scaling" / "numeric.py"
NDARRAY = ROOT / "benchmarks" / "scaling" / "workloads" / "ndarray_elementwise.py"

REGIMES: dict[str, dict[str, Any]] = {
    "o2-default": {"opt": None, "compile_extra": [], "link_extra": []},
    "o3": {"opt": "-O3", "compile_extra": [], "link_extra": []},
    "o3-march-native": {"opt": "-O3", "compile_extra": ["-march=native"], "link_extra": []},
    "o3-march-x86-64-v3": {"opt": "-O3", "compile_extra": ["-march=x86-64-v3"], "link_extra": []},
    "o3-march-native-lto": {
        "opt": "-O3",
        "compile_extra": ["-march=native", "-flto"],
        "link_extra": ["-flto"],
    },
}

CASES: dict[str, int] = {
    "sum_squares": 2_000_000,
    "floor_sum": 2_000_000,
    "horner": 2_000_000,
    "repeat_len": 800,
    "ndarray_elementwise": 0,
}

ARRAY_CASES = {"ndarray_elementwise"}

REWRITE_NOTE = (
    "numeric spikes compile with the default host toolchain; package prebuilt runtime "
    "objects are disabled inside the shim so every regime measures the same cold-cache shape"
)


def spell_compile_flag(flag: str, argv: list[str]) -> str:
    """Spell a conceptual clang flag for the compiler driver actually in use."""
    zig_driver = bool(argv) and Path(argv[0]).name == "zig"
    if not zig_driver:
        return flag
    if flag == "-march=native":
        return "-mcpu=native"
    if flag == "-march=x86-64-v3":
        return "-mcpu=x86_64_v3"
    return flag


def rewrite_argv(argv: list[str], regime: str) -> list[str]:
    """Rewrite one toolchain argv for the regime, leaving non-cc argv untouched."""
    spec = REGIMES[regime]
    opt = spec["opt"]
    if opt is None:
        return list(argv)
    out = list(argv)
    is_compile = "-c" in out and "-O2" in out
    if is_compile:
        out = [opt if arg == "-O2" else arg for arg in out]
        compile_at = out.index("-c")
        out[compile_at:compile_at] = [spell_compile_flag(str(flag), argv) for flag in spec["compile_extra"]]
        return out
    object_inputs = any(arg.endswith(".o") for arg in out)
    is_link = object_inputs and "-o" in out and "-c" not in out
    if is_link:
        out.extend(str(flag) for flag in spec["link_extra"])
    return out


def install_compile_shim(regime: str, stats_path: Path) -> None:
    """Install the compile-process monkeypatches for one shim invocation."""
    from pyscriptc import rtcache

    original_key_for = rtcache.key_for

    def key_for(
        source: Path,
        runtime: Path,
        cc: list[str],
        flags: list[str],
        extra_dirs: tuple[Path, ...] = (),
    ) -> str:
        salted = [*flags, f"pysc-opt-spike={regime}"]
        return original_key_for(source, runtime, cc, salted, extra_dirs)

    rtcache.key_for = key_for

    def no_prebuilt(
        source: Path,
        runtime: Path,
        cc: list[str],
        flags: list[str],
        extra_dirs: tuple[Path, ...] | list[Path] = (),
    ) -> Path | None:
        return None

    rtcache.prebuilt_for = no_prebuilt

    original_run_jobs = rtcache.run_jobs

    def run_jobs(jobs: list[tuple[list[str], Path | None]]) -> subprocess.CompletedProcess[str] | None:
        stats_path.write_text(json.dumps({"cc_jobs": len(jobs), "prebuilt": "disabled"}) + "\n", encoding="utf-8")
        return original_run_jobs(jobs)

    rtcache.run_jobs = run_jobs

    original_run = subprocess.run

    def run(argv: Any, *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        if isinstance(argv, list) and all(isinstance(part, str) for part in argv):
            argv = rewrite_argv(argv, regime)
        return original_run(argv, *args, **kwargs)

    subprocess.run = run


def shim_main(argv: list[str]) -> int:
    """The compile-side entry point: `opt_spike.py SOURCE [compile args...]`."""
    regime = os.environ.get("PYSC_OPT_SPIKE_REGIME", "")
    stats_text = os.environ.get("PYSC_OPT_SPIKE_STATS", "")
    if regime not in REGIMES or not stats_text:
        print("opt-spike shim needs PYSC_OPT_SPIKE_REGIME and PYSC_OPT_SPIKE_STATS", file=sys.stderr)
        return 2
    install_compile_shim(regime, Path(stats_text))
    from pyscriptc import cli

    return cli.main(["compile", *argv])


def compile_once(
    regime: str, case: str, size: int, output: Path, cache_root: Path, stats_path: Path
) -> tuple[int, str]:
    source = NDARRAY if case in ARRAY_CASES else NUMERIC
    call = "run" if case in ARRAY_CASES else case
    call_args: list[Any] = [] if case in ARRAY_CASES else [size]
    env = dict(os.environ)
    env["PYSC_OPT_SPIKE_SHIM"] = "1"
    env["PYSC_OPT_SPIKE_REGIME"] = regime
    env["PYSC_OPT_SPIKE_STATS"] = str(stats_path)
    env["PYSC_RT_CACHE_DIR"] = str(cache_root)
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        str(source),
        "--emit",
        "bin",
        "--call",
        call,
        "--args",
        literal_args(call_args),
        "--skip-check",
        "-o",
        str(output),
    ]
    started = time.perf_counter()
    completed = subprocess.run(command, capture_output=True, text=True, env=env)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        tail = detail[-1] if detail else f"exit {completed.returncode}"
        raise RuntimeError(f"{regime}/{case} compile failed: {tail}")
    return elapsed_ms, completed.stderr


def cache_stats(root: Path) -> dict[str, int]:
    objects = list(root.glob("*.o")) if root.is_dir() else []
    return {
        "entries": len(objects),
        "bytes": sum(path.stat().st_size for path in objects if path.exists()),
    }


def compile_case(regime: str, case: str, size: int, work: Path) -> dict[str, Any]:
    """Compile one row twice: once into an empty object cache, once warm."""
    binary = work / regime / f"{case}-{size}"
    cache_root = work / regime / "rt-cache" / case
    stats_path = work / regime / f"{case}-stats.json"
    binary.parent.mkdir(parents=True, exist_ok=True)
    cold_ms, _stderr = compile_once(regime, case, size, binary, cache_root, stats_path)
    cold_stats = json.loads(stats_path.read_text(encoding="utf-8"))
    cache_after_cold = cache_stats(cache_root)
    warm_ms, _stderr = compile_once(regime, case, size, binary, cache_root, stats_path)
    warm_stats = json.loads(stats_path.read_text(encoding="utf-8"))
    expected_stdout: str | None = None
    if case not in ARRAY_CASES:
        oracle = cpython_stdout(NUMERIC, case, [size])
        if oracle.returncode != 0:
            raise RuntimeError(f"oracle failed for {case}: {oracle.stderr.strip()}")
        expected_stdout = oracle.stdout
    return {
        "regime": regime,
        "case": case,
        "size": size,
        "compile_cold_ms": cold_ms,
        "compile_warm_ms": warm_ms,
        "cold_cc_jobs": cold_stats["cc_jobs"],
        "warm_cc_jobs": warm_stats["cc_jobs"],
        "cache_entries": cache_after_cold["entries"],
        "cache_bytes": cache_after_cold["bytes"],
        "binary_bytes": binary.stat().st_size,
        "binary": binary,
        "expected_stdout": expected_stdout,
    }


def measure_interleaved(rows: list[dict[str, Any]], reps: int) -> None:
    """Measure rows round-robin so machine load is shared across regimes."""
    samples: dict[int, list[float]] = {id(row): [] for row in rows}
    rss: dict[int, list[int]] = {id(row): [] for row in rows}
    stdout_by_row: dict[int, str] = {}
    for _ in range(reps):
        for row in rows:
            binary = row["binary"]
            sample = measure_command([str(binary)])
            if sample.returncode != 0:
                raise RuntimeError(f"{binary} exited {sample.returncode}: {sample.stderr.strip()}")
            expected = row["expected_stdout"]
            if expected is not None and sample.stdout != expected:
                raise RuntimeError(f"{binary} output differed from the oracle")
            samples[id(row)].append(sample.elapsed_ms)
            rss[id(row)].append(sample.rss_kb)
            stdout_by_row[id(row)] = sample.stdout
    for row in rows:
        row_samples = samples[id(row)]
        row["runtime_ms"] = round(median(row_samples), 3)
        row["runtime_min_ms"] = round(min(row_samples), 3)
        row["runtime_samples_ms"] = [round(sample, 3) for sample in row_samples]
        row["rss_kb"] = max(rss[id(row)])
        row["stdout"] = stdout_by_row[id(row)]
        del row["binary"]
        del row["expected_stdout"]


def measure_matrix(selected: dict[str, int], regimes: list[str], work: Path, reps: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for case, size in selected.items():
        for regime in regimes:
            row = compile_case(regime, case, size, work)
            rows.append(row)
            print(f"compiled {regime}/{case}: cold {row['compile_cold_ms']} ms", flush=True)
    measure_interleaved(rows, reps)
    for row in rows:
        print(f"{row['regime']}/{row['case']}: runtime {row['runtime_ms']:.3f} ms", flush=True)
    return rows


def markdown_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        (
            "| case | regime | runtime ms | vs default | cold compile ms | warm compile ms | "
            "cc jobs cold/warm | cache MB | binary bytes | bit-exact |"
        ),
        "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |",
    ]
    defaults: dict[str, float] = {row["case"]: row["runtime_ms"] for row in rows if row["regime"] == "o2-default"}
    for row in rows:
        base = defaults.get(row["case"], row["runtime_ms"])
        ratio = row["runtime_ms"] / max(base, 0.001)
        lines.append(
            (
                "| {case} | {regime} | {runtime:.3f} | {ratio:.3f}x | {cold} | {warm} | "
                "{cold_jobs}/{warm_jobs} | {cache_mb:.1f} | {binary} | {exact} |"
            ).format(
                case=row["case"],
                regime=row["regime"],
                runtime=row["runtime_ms"],
                ratio=ratio,
                cold=row["compile_cold_ms"],
                warm=row["compile_warm_ms"],
                cold_jobs=row["cold_cc_jobs"],
                warm_jobs=row["warm_cc_jobs"],
                cache_mb=row.get("cache_bytes", 0) / 1_000_000,
                binary=row["binary_bytes"],
                exact="yes" if row["bit_exact"] else "no",
            )
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("PYSC_OPT_SPIKE_SHIM") == "1":
        return shim_main(sys.argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="write the raw JSON rows here")
    parser.add_argument("--markdown", type=Path, help="write the markdown table here")
    parser.add_argument("--reps", type=int, default=30)
    parser.add_argument("--only", help="comma-separated case names")
    parser.add_argument("--regimes", help="comma-separated regime names")
    parser.add_argument("--keep", type=Path, help="keep the measurement tree at this path")
    args = parser.parse_args(argv)
    if args.reps < 1:
        print("--reps must be at least 1", file=sys.stderr)
        return 2
    selected = CASES
    regimes = list(REGIMES)
    if args.only:
        wanted = {part.strip() for part in args.only.split(",") if part.strip()}
        selected = {name: size for name, size in CASES.items() if name in wanted}
        if not selected:
            print(f"no opt-spike case matches {args.only}", file=sys.stderr)
            return 2
    if args.regimes:
        regimes = [part.strip() for part in args.regimes.split(",") if part.strip()]
        unknown = [regime for regime in regimes if regime not in REGIMES]
        if unknown:
            print(f"unknown opt-spike regime: {unknown[0]}", file=sys.stderr)
            return 2

    if args.keep is not None:
        args.keep.mkdir(parents=True, exist_ok=True)
        rows = measure_matrix(selected, regimes, args.keep, args.reps)
    else:
        with tempfile.TemporaryDirectory(prefix="pysc-opt-spike-") as tmp:
            rows = measure_matrix(selected, regimes, Path(tmp), args.reps)
    defaults = {row["case"]: row["stdout"] for row in rows if row["regime"] == "o2-default"}
    for row in rows:
        row["same_as_default"] = row["stdout"] == defaults.get(row["case"], row["stdout"])
        row["bit_exact"] = row["same_as_default"]
    payload = {"note": REWRITE_NOTE, "rows": rows}
    if args.out is not None:
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    table = markdown_table(rows)
    if args.markdown is not None:
        args.markdown.write_text(table, encoding="utf-8")
    else:
        print("\n" + table, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
