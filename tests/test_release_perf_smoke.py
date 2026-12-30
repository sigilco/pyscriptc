"""The release perf smoke runner and its workflow wiring."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "release_perf_smoke", ROOT / ".github" / "scripts" / "release_perf_smoke.py"
)
smoke = importlib.util.module_from_spec(_SPEC)
sys.modules["release_perf_smoke"] = smoke
assert _SPEC.loader is not None
_SPEC.loader.exec_module(smoke)


def test_missing_reference_is_a_manual_skip(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    code = smoke.main(["--reference", str(tmp_path / "absent.json"), "--out", str(out)])
    assert code == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["status"] == "manual"
    assert "skipped" in result["detail"]


def test_passing_smoke_writes_a_pass_result(monkeypatch, tmp_path: Path) -> None:
    reference = tmp_path / "reference.json"
    reference.write_text("{}", encoding="utf-8")
    out = tmp_path / "result.json"
    seen: dict[str, object] = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["timeout"] = kwargs["timeout"]
        return subprocess.CompletedProcess(command, 0, stdout="within reference reference.json\n", stderr="")

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    monkeypatch.setenv("PERF_SMOKE_WORKLOADS", "dict-64k,sum-squares")
    monkeypatch.setenv("PERF_SMOKE_RUNS", "3")
    monkeypatch.setenv("PERF_SMOKE_TIMEOUT_SECONDS", "123")
    code = smoke.main(["--reference", str(reference), "--out", str(out)])
    assert code == 0
    command = seen["command"]
    assert command[command.index("--workloads") + 1] == "dict-64k,sum-squares"
    assert command[command.index("--runs") + 1] == "3"
    assert seen["timeout"] == 123
    assert json.loads(out.read_text(encoding="utf-8"))["status"] == "pass"


def test_failing_smoke_writes_a_fail_result(monkeypatch, tmp_path: Path) -> None:
    reference = tmp_path / "reference.json"
    reference.write_text("{}", encoding="utf-8")
    out = tmp_path / "result.json"

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            stdout="",
            stderr="reference check failed:\n  dict-64k: time 1.0x CPython is below 2.0x\n",
        )

    monkeypatch.setattr(smoke.subprocess, "run", fake_run)
    code = smoke.main(["--reference", str(reference), "--out", str(out)])
    assert code == 1
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["status"] == "fail"
    assert "dict-64k" in result["detail"]


def test_workflows_wire_the_perf_smoke_and_keep_thresholds_in_env() -> None:
    cut = (ROOT / ".github" / "workflows" / "cut-release.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    workloads = "dict-64k,set-20k,json-64k,copyfile-128mb,sha256-8k,sum-squares,json-roundtrip"
    for workflow in (cut, release):
        assert f'PERF_SMOKE_WORKLOADS: "{workloads}"' in workflow
        assert 'PERF_SMOKE_RUNS: "5"' in workflow
        assert 'PERF_SMOKE_TIMEOUT_SECONDS: "600"' in workflow
        assert "release_perf_smoke.py" in workflow
    assert "--perf-smoke-result /tmp/cut-release/perf-smoke.json" in cut
    assert "- name: Perf smoke" in release


def test_cut_release_uses_public_prerelease_tag_spelling() -> None:
    cut = (ROOT / ".github" / "workflows" / "cut-release.yml").read_text(encoding="utf-8")
    assert "TAG: ${{ steps.plan.outputs.tag }}" in cut
    assert "TAG: v${{ steps.plan.outputs.version }}" not in cut
    assert 'msg="chore(release): $TAG"' in cut
    assert '--title "chore(release): $TAG"' in cut
    assert "release_bar.tag_version(prev)" in cut
    assert "sys.modules[spec.name] = release_bar" in cut
