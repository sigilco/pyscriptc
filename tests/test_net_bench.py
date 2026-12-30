"""The net receipt is wired: the workload compiles, matches CPython, and the runner parses."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from benchmarks.net.check import check_report
from benchmarks.net.run import _split_stderr
from benchmarks.net.server import Server

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "benchmarks" / "net" / "workloads" / "client.py"


def test_server_binds_an_ephemeral_port_and_stops() -> None:
    server = Server(threaded=False)
    server.start()
    try:
        assert server.port > 0
        body = urllib_get(f"http://127.0.0.1:{server.port}/probe")
        assert body == b"net-benchmark-ok\n"
    finally:
        server.stop()


def test_client_compiles_and_matches_cpython(tmp_path: Path) -> None:
    with Server(threaded=False) as server:
        url = f"http://127.0.0.1:{server.port}/bench"
        binary = tmp_path / "client"
        compiled = subprocess.run(
            [sys.executable, "-m", "pyscriptc", "compile", str(CLIENT), "--emit", "bin", "-o", str(binary)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert compiled.returncode == 0, compiled.stderr
        args = [url, "seq-get", "10", "1"]
        native = subprocess.run([str(binary), *args], capture_output=True, text=True, check=False)
        cpython = subprocess.run([sys.executable, str(CLIENT), *args], capture_output=True, text=True, check=False)
        assert native.returncode == 0, native.stderr
        assert cpython.returncode == 0, cpython.stderr
        assert native.stdout == cpython.stdout
        assert native.stdout.startswith("requests=10")
        assert _split_stderr(native.stderr) > 0
        assert _split_stderr(cpython.stderr) > 0


def test_load_client_reports_every_latency(tmp_path: Path) -> None:
    load_client = ROOT / "benchmarks" / "net" / "workloads" / "load_client.py"
    with Server(threaded=True) as server:
        url = f"http://127.0.0.1:{server.port}/bench"
        done = subprocess.run(
            [sys.executable, str(load_client), url, "get", "40", "4"],
            capture_output=True,
            text=True,
            check=False,
        )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == "requests=40"
    latencies = [float(line.split("=", 1)[1]) for line in lines if line.startswith("latency_s=")]
    assert len(latencies) == 40
    assert _split_stderr(done.stderr) > 0


def _reference() -> dict:
    return json.loads((ROOT / "benchmarks" / "net" / "reference.json").read_text(encoding="utf-8"))


def _reference_shaped_report(native_scale: float = 1.0, rps_scale: float = 1.0, p99_scale: float = 1.0) -> dict:
    reference = _reference()
    variants = []
    for kind, ref_variant in reference["variants"].items():
        client = []
        for mode, ratio in ref_variant["client"].items():
            client.append(
                {
                    "mode": mode,
                    "status": "ok",
                    "native_per_request_cpu_ms": ratio * native_scale,
                    "cpython_per_request_cpu_ms": 1.0,
                }
            )
        server = {
            "get_rps": ref_variant["server"]["get_rps"] * rps_scale,
            "post_rps": ref_variant["server"]["post_rps"] * rps_scale,
            "get_p99_ms": ref_variant["server"]["get_p99_ms"] * p99_scale,
        }
        variants.append({"server_kind": kind, "client": client, "server": server})
    return {"schema": 1, "variants": variants}


def test_check_accepts_the_reference_shape() -> None:
    assert check_report(_reference_shaped_report(), _reference()) == []


def test_check_flags_only_beyond_the_client_margin() -> None:
    assert check_report(_reference_shaped_report(native_scale=1.9), _reference()) == []
    problems = check_report(_reference_shaped_report(native_scale=2.1), _reference())
    assert len(problems) == 8
    assert all("native/cpython CPU ratio" in problem for problem in problems)


def test_check_flags_server_throughput_and_latency_regressions() -> None:
    throughput = check_report(_reference_shaped_report(rps_scale=0.2), _reference())
    assert len(throughput) == 4
    assert all("throughput" in problem for problem in throughput)
    latency = check_report(_reference_shaped_report(p99_scale=4.1), _reference())
    assert len(latency) == 2
    assert all("latency" in problem for problem in latency)


def test_check_flags_a_mismatched_client_row() -> None:
    report = _reference_shaped_report()
    report["variants"][0]["client"][0]["status"] = "mismatch"
    report["variants"][0]["client"][0]["detail"] = "compiled output moved"
    problems = check_report(report, _reference())
    assert problems == ["single/seq-get: client row is not ok (compiled output moved)"]


def test_nightly_wires_the_network_receipt_as_a_failure_lane() -> None:
    workflow = (ROOT / ".github" / "workflows" / "nightly.yml").read_text(encoding="utf-8")
    assert "net-receipt:" in workflow
    assert "uv run python -m benchmarks.net.run" in workflow
    assert "uv run python -m benchmarks.net.check nightly/net/net.json" in workflow
    assert "libcurl4-openssl-dev" in workflow
    assert "nightly-net-${{ github.run_id }}" in workflow
    report = workflow.split("report-failure:")[-1]
    assert "net-receipt" in report.split("if:")[0]
    assert "needs.net-receipt.outputs.failed" in report
    assert "Network receipt: %s" in report


def urllib_get(url: str) -> bytes:
    import urllib.request

    with urllib.request.urlopen(url) as resp:
        return resp.read()
