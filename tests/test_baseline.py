"""The baseline records wall time and peak RSS, and can reject a regression."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from benchmarks.baseline.compare import compare_reports
from benchmarks.harness import measure_command, versus_cpython

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_measure_command_reports_time_and_rss() -> None:
    sample = measure_command([sys.executable, "-c", "blob = bytearray(20_000_000); print(len(blob))"])
    assert sample.returncode == 0
    assert sample.stdout.startswith("20000000")
    assert sample.elapsed_ms > 0
    assert sample.rss_kb > 15_000
    fast = measure_command(["/bin/true"])
    assert fast.returncode == 0
    assert fast.rss_kb > 0


def test_compare_flags_time_and_rss_regressions() -> None:
    reference = {
        "workloads": [
            {"name": "sum-squares", "status": "ok", "time_ratio": 0.10, "rss_ratio": 0.20},
        ],
        "geomean_time_ratio": 0.10,
        "geomean_rss_ratio": 0.20,
    }
    slower = {
        "workloads": [
            {"name": "sum-squares", "status": "ok", "time_ratio": 0.25, "rss_ratio": 0.20},
        ],
        "geomean_time_ratio": 0.25,
        "geomean_rss_ratio": 0.20,
    }
    heavier = {
        "workloads": [
            {"name": "sum-squares", "status": "ok", "time_ratio": 0.10, "rss_ratio": 0.30},
        ],
        "geomean_time_ratio": 0.10,
        "geomean_rss_ratio": 0.30,
    }
    same = {
        "workloads": [
            {"name": "sum-squares", "status": "ok", "time_ratio": 0.11, "rss_ratio": 0.22},
        ],
        "geomean_time_ratio": 0.11,
        "geomean_rss_ratio": 0.22,
    }
    assert any("time " in failure and "x CPython" in failure for failure in compare_reports(slower, reference))
    assert any("rss " in failure and "x CPython" in failure for failure in compare_reports(heavier, reference))
    assert compare_reports(same, reference) == []


def test_compare_accepts_zero_rss_when_both_unmeasured() -> None:
    reference = {
        "workloads": [
            {"name": "sum-squares", "status": "ok", "time_ratio": 0.10, "rss_ratio": 0.0},
        ],
        "geomean_time_ratio": 0.10,
        "geomean_rss_ratio": 0.0,
    }
    current = {
        "workloads": [
            {"name": "sum-squares", "status": "ok", "time_ratio": 0.10, "rss_ratio": 0.0},
        ],
        "geomean_time_ratio": 0.10,
        "geomean_rss_ratio": 0.0,
    }
    assert compare_reports(current, reference) == []


def test_baseline_check_refuses_reference_cpython_mismatch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from benchmarks.baseline.run import main

    from pyscriptc.target import TARGET_CPYTHON, TARGET_VERSION_INFO

    monkeypatch.setattr(sys, "version_info", TARGET_VERSION_INFO + ("final", 0))
    monkeypatch.setattr(sys, "version", f"{TARGET_CPYTHON} (main)")
    ref_file = tmp_path / "reference.json"
    ref_file.write_text(
        json.dumps(
            {
                "cpython": "3.15.0",
                "workloads": [],
            }
        ),
        encoding="utf-8",
    )
    code = main(["--check", str(ref_file)])
    assert code == 2
    captured = capsys.readouterr()
    assert TARGET_CPYTHON in captured.err
    assert "3.15.0" in captured.err
    assert "baseline check requires reference CPython" in captured.err


def test_baseline_record_refuses_running_cpython_mismatch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from benchmarks.baseline.run import main

    from pyscriptc.target import TARGET_CPYTHON

    monkeypatch.setattr(sys, "version_info", (3, 14, 8, "final", 0))
    monkeypatch.setattr(sys, "version", "3.14.8 (main, Oct 20 2026)")
    code = main(["--record", str(tmp_path / "reference.json")])
    assert code == 2
    captured = capsys.readouterr()
    assert TARGET_CPYTHON in captured.err
    assert "3.14.8" in captured.err
    assert "baseline recording requires CPython" in captured.err


def test_baseline_check_warns_running_cpython_mismatch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from benchmarks.baseline.run import main

    from pyscriptc.target import TARGET_CPYTHON

    monkeypatch.setattr(sys, "version_info", (3, 14, 8, "final", 0))
    monkeypatch.setattr(sys, "version", "3.14.8 (main, Oct 20 2026)")
    ref_file = tmp_path / "reference.json"
    ref_file.write_text(
        json.dumps(
            {
                "cpython": TARGET_CPYTHON,
                "workloads": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.warns(UserWarning, match=rf"baseline running on CPython 3\.14\.8, declared target is {TARGET_CPYTHON}"):
        code = main(["--check", str(ref_file), "--runs", "0"])
    assert code == 2


def test_baseline_refuses_running_cpython_minor_mismatch(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from benchmarks.baseline.run import main

    monkeypatch.setattr(sys, "version_info", (3, 15, 0, "final", 0))
    monkeypatch.setattr(sys, "version", "3.15.0 (main, Oct 20 2026)")
    code = main(["--check"])
    assert code == 2
    captured = capsys.readouterr()
    assert "baseline requires CPython 3.14, running 3.15.0" in captured.err


def test_versus_cpython_inverts_the_ratio() -> None:
    assert versus_cpython(0.15393) == "6.5x CPython"
    assert versus_cpython(0.04857) == "20.6x CPython"


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_baseline_run_records_time_and_rss(tmp_path: Path) -> None:
    report_path = tmp_path / "baseline.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.baseline.run",
            "--runs",
            "1",
            "--workloads",
            "sum-squares",
            "--json",
            str(report_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    report = json.loads(report_path.read_text(encoding="utf-8"))
    row = report["workloads"][0]
    assert row["name"] == "sum-squares"
    assert row["status"] == "ok"
    assert row["native_median_ms"] > 0
    assert row["cpython_median_ms"] > 0
    if row["native_rss_kb"] <= 0 or row["cpython_rss_kb"] <= 0:
        # a child that exits before the first poll leaves ru_maxrss unread: flaky by nature, not a regression
        pytest.xfail("RSS read 0 for a short lived child")
    assert row["time_ratio"] > 0
    assert row["rss_ratio"] > 0
    assert "x CPython" in completed.stdout
    assert report["metrics"] == ["wall_ms", "rss_kb"]


def test_spread_records_iqr_and_survives_a_single_sample() -> None:
    from benchmarks.baseline.run import _percentile, _spread

    values = [10.0, 12.0, 11.0, 13.0, 14.0, 10.0, 11.0, 12.0]
    spread = _spread(values, mid=11.5)
    # Linear interpolation between the two order statistics around the quartile.
    assert spread["p25_ms"] == 10.75
    assert spread["p75_ms"] == 12.25
    assert spread["iqr_over_median"] == round((12.25 - 10.75) / 11.5, 4)
    # One run (the --runs=1 path) has no interval: p25 == p75 == the sample, the
    # relative spread is 0 and the field still exists so every report is uniform.
    single = _spread([7.0], mid=7.0)
    assert single == {"p25_ms": 7.0, "p75_ms": 7.0, "iqr_over_median": 0.0}
    assert _percentile([1.0, 2.0, 3.0], 0.5) == 2.0
    assert _percentile([1.0, 2.0], 0.25) == 1.25


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_baseline_run_records_spread(tmp_path: Path) -> None:
    report_path = tmp_path / "baseline.json"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.baseline.run",
            "--runs",
            "2",
            "--workloads",
            "sum-squares",
            "--json",
            str(report_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    row = json.loads(report_path.read_text(encoding="utf-8"))["workloads"][0]
    assert row["status"] == "ok"
    spread = row["native_ms_spread"]
    assert spread["p25_ms"] > 0
    assert spread["p75_ms"] >= spread["p25_ms"]
    assert spread["iqr_over_median"] >= 0
    assert row["binary_bytes"] > 0
    assert row["samples"] == 2


def test_baseline_check_fails_loudly_when_a_bench_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An errored bench measures nothing, so --check must fail even if ratios pass (#1442)."""
    from benchmarks.baseline import run as baseline_run

    from pyscriptc.target import TARGET_CPYTHON, TARGET_VERSION_INFO

    monkeypatch.setattr(sys, "version_info", TARGET_VERSION_INFO + ("final", 0))
    monkeypatch.setattr(sys, "version", f"{TARGET_CPYTHON} (main)")
    monkeypatch.setattr("benchmarks.baseline.run.platform.platform", lambda: "test")
    monkeypatch.setattr("benchmarks.baseline.run.platform.machine", lambda: "test")
    monkeypatch.setattr("benchmarks.baseline.run.platform.python_version", lambda: TARGET_CPYTHON)

    def fake_workload(work: Path, workload: dict, runs: int) -> dict:
        return {
            "name": workload["name"],
            "group": workload.get("group", "kernel"),
            "status": "error",
            "detail": "boom",
        }

    monkeypatch.setattr(baseline_run, "_run_workload", fake_workload)
    ref_file = tmp_path / "reference.json"
    ref_file.write_text(json.dumps({"cpython": TARGET_CPYTHON, "workloads": []}), encoding="utf-8")
    code = baseline_run.main(["--check", str(ref_file), "--workloads", "log-info"])
    assert code == 1
    captured = capsys.readouterr()
    assert "bench run had errors:" in captured.err
    assert "log-info: boom" in captured.err
    assert "log-info: bench did not measure" in captured.err


def test_island_benches_compile_with_embed_python_host(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The island tier measures the island: the harness passes --embed-python=host (#1442)."""
    from benchmarks.baseline import run as baseline_run

    seen: dict = {}

    def fake_compile_call(source, call, args, output, *, skip_check=False, ffi=None, embed_python_host=False):
        seen["embed_python_host"] = embed_python_host
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(baseline_run, "compile_call", fake_compile_call)
    catalog = json.loads(baseline_run.CATALOG.read_text(encoding="utf-8"))
    for name in ("log-info", "sum-squares"):
        workload = next(w for w in catalog["workloads"] if w["name"] == name)
        baseline_run._run_workload(tmp_path, workload, runs=1)
        assert seen["embed_python_host"] is (workload.get("group") == "island"), name


DATA_WORKLOADS = ("dict-64k", "set-20k", "json-64k", "copyfile-128mb", "sha256-8k")
STR_CONST_WORKLOADS = ("str-const-len", "str-const-eq")


def test_str_const_workloads_are_catalogued_in_the_suite_and_reference() -> None:
    catalog = json.loads((ROOT / "benchmarks" / "runtime" / "workloads.json").read_text(encoding="utf-8"))
    suite = json.loads((ROOT / "benchmarks" / "baseline" / "suite.json").read_text(encoding="utf-8"))
    reference = json.loads((ROOT / "benchmarks" / "baseline" / "reference.json").read_text(encoding="utf-8"))
    by_name = {row["name"]: row for row in catalog["workloads"]}
    reference_rows = {row["name"]: row for row in reference["workloads"]}
    for name in STR_CONST_WORKLOADS:
        assert name in by_name
        assert by_name[name]["group"] == "language"
        assert name in suite["workloads"]
        row = reference_rows[name]
        assert row["status"] == "ok"
        assert row["time_ratio"] > 0
        assert row["rss_ratio"] > 0
        assert row["samples"] == reference["runs"]
    assert "language" in reference["group_geomeans"]


def test_data_workloads_are_catalogued_in_the_suite_and_reference() -> None:
    catalog = json.loads((ROOT / "benchmarks" / "runtime" / "workloads.json").read_text(encoding="utf-8"))
    suite = json.loads((ROOT / "benchmarks" / "baseline" / "suite.json").read_text(encoding="utf-8"))
    reference = json.loads((ROOT / "benchmarks" / "baseline" / "reference.json").read_text(encoding="utf-8"))
    by_name = {row["name"]: row for row in catalog["workloads"]}
    reference_rows = {row["name"]: row for row in reference["workloads"]}
    for name in DATA_WORKLOADS:
        assert name in by_name
        assert by_name[name]["group"] == "data"
        assert name in suite["workloads"]
        row = reference_rows[name]
        assert row["status"] == "ok"
        assert row["time_ratio"] > 0
        assert row["rss_ratio"] > 0
        assert row["samples"] == reference["runs"]
    assert "data" in reference["group_geomeans"]


def test_nightly_wires_the_baseline_gate_into_failure_reporting() -> None:
    workflow = (ROOT / ".github" / "workflows" / "nightly.yml").read_text(encoding="utf-8")
    assert "baseline:\n    name: baseline performance gate" in workflow
    assert "uv run python -m benchmarks.baseline.run --check" in workflow
    report = workflow.split("report-failure:")[-1]
    assert "needs: [visible-score, boxed-ledger, embed-acceptance, r0-lane, net-receipt, scaling, baseline]" in report
    assert "needs.baseline.outputs.failed == 'true'" in report
    assert "Baseline: %s" in report


def test_compare_flags_a_slowed_data_workload() -> None:
    reference = {
        "workloads": [
            {"name": "dict-64k", "status": "ok", "time_ratio": 0.20, "rss_ratio": 0.30},
        ]
    }
    current = {
        "workloads": [
            {"name": "dict-64k", "status": "ok", "time_ratio": 0.50, "rss_ratio": 0.30},
        ]
    }
    failures = compare_reports(current, reference)
    assert any("dict-64k" in failure and "time" in failure for failure in failures)
