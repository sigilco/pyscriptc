"""The check command (#2279): compile diagnostics without artifact or
execution - the verdict the compile would reach, nothing written."""

import json
import subprocess
import sys
from pathlib import Path

NATIVE_SOURCE = '''\
import json

def main() -> None:
    print(json.dumps({"a": 1}))

main()
'''

ISLAND_SOURCE = '''\
import os

def main() -> None:
    for entry in os.scandir("."):
        print(entry.name)

main()
'''


def _check(source: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "check", str(source), *flags],
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_check_native_verdict(tmp_path: Path) -> None:
    prog = tmp_path / "prog.py"
    prog.write_text(NATIVE_SOURCE)
    result = _check(prog)
    assert result.returncode == 0
    assert "compiles native" in result.stdout


def test_check_island_verdict_names_the_units(tmp_path: Path) -> None:
    prog = tmp_path / "prog.py"
    prog.write_text(ISLAND_SOURCE)
    result = _check(prog, "--no-strict")
    assert result.returncode == 0
    assert "island plane" in result.stdout


def test_check_writes_no_artifacts(tmp_path: Path) -> None:
    prog = tmp_path / "prog.py"
    prog.write_text(NATIVE_SOURCE)
    before = set(tmp_path.iterdir())
    result = _check(prog)
    assert result.returncode == 0
    assert set(tmp_path.iterdir()) == before


def test_check_strict_refuses_what_default_accepts(tmp_path: Path) -> None:
    prog = tmp_path / "prog.py"
    prog.write_text(ISLAND_SOURCE)
    strict = _check(prog, "--strict")
    assert strict.returncode == 3


def test_check_json_is_the_report_envelope(tmp_path: Path) -> None:
    prog = tmp_path / "prog.py"
    prog.write_text(ISLAND_SOURCE)
    result = _check(prog, "--json", "--no-strict")
    assert result.returncode == 0
    report = json.loads(result.stdout)
    assert report["outcome"] in {"mixed", "island"}
    assert report["requiresLibpython"] is True
    assert any(note.get("plane") == "island" for note in report["notes"])


def test_check_json_native(tmp_path: Path) -> None:
    prog = tmp_path / "prog.py"
    prog.write_text(NATIVE_SOURCE)
    result = _check(prog, "--json")
    report = json.loads(result.stdout)
    assert report["outcome"] == "native"
    assert report["requiresLibpython"] is False
