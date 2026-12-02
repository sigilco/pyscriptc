"""Tests for the assess offload-boundary report (issue #1458)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyscriptc import cli

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "boundary"


@pytest.fixture(autouse=True)
def cache_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "cache"
    monkeypatch.setenv("PYSC_CACHE_DIR", str(home))
    monkeypatch.delenv("PYSC_NO_RUN_CACHE", raising=False)
    return home


def test_boundary_report_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    """One top-level island import demotes several native functions."""
    code = cli.main(["assess", str(FIXTURE), "--json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)

    boundary = data["boundary"]
    assert boundary["schemaVersion"] == 1
    summary = boundary["summary"]
    assert summary["islandDefinitions"] == 5
    assert summary["forcedIsland"] == 3
    assert summary["accidental"] == 2
    assert summary["deliberate"] == 0
    assert summary["forcedIsland"] + summary["accidental"] + summary["deliberate"] == summary["islandDefinitions"]

    causes = {entry["cause"]: entry for entry in boundary["topCauses"]}
    forced = causes["web.py: import flask"]
    assert forced["kind"] == "forced-island"
    assert forced["affectedDefinitions"] == 3
    assert forced["affectedModules"] == 1
    assert forced["recoverable"] == 3
    assert forced["extractionUnit"] == "web.py"
    assert sorted(forced["definitions"]) == ["parse_header", "render_size", "route_key"]
    assert "flask" in forced["suggestion"]

    accidental = causes["glue.py: module top level"]
    assert accidental["kind"] == "accidental"
    assert accidental["affectedDefinitions"] == 2
    assert accidental["recoverable"] == 2
    assert "HERE = os.getcwd()" in accidental["suggestion"]

    by_file = {b["file"]: b for b in boundary["boundaries"]}
    assert by_file["web.py"]["kind"] == "forced-island"
    assert by_file["web.py"]["forcedBy"] == ["import flask"]
    assert by_file["glue.py"]["kind"] == "accidental"
    assert by_file["glue.py"]["demoted"] == ["collapse", "normalize"]


def test_boundary_report_text(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["assess", str(FIXTURE)])
    assert code == 0
    text = capsys.readouterr().out
    assert "Offload boundaries:" in text
    assert "5 island definitions (3 forced, 2 accidental, 0 deliberate)" in text
    assert "web.py: import flask [forced-island]" in text
    assert "glue.py: module top level [accidental]" in text
    assert "extract parse_header" in text


def test_boundary_report_absent_without_island(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = tmp_path / "typed.py"
    script.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")

    code = cli.main(["assess", str(script), "--json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["boundary"]["summary"]["islandDefinitions"] == 0
    assert data["boundary"]["topCauses"] == []
    assert data["boundary"]["boundaries"] == []

    code = cli.main(["assess", str(script)])
    assert code == 0
    assert "Offload boundaries:" not in capsys.readouterr().out


def test_boundary_report_marked_island_is_deliberate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = tmp_path / "marked.py"
    script.write_text(
        "from pyscriptc._annotations import island\n\n\n@island\ndef boxed(x: int) -> int:\n    return x + 1\n",
        encoding="utf-8",
    )

    code = cli.main(["assess", str(script), "--json"])
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    summary = data["boundary"]["summary"]
    if summary["islandDefinitions"]:
        assert summary["deliberate"] >= 1
        assert all(entry["kind"] == "deliberate" for entry in data["boundary"]["topCauses"])
