"""Tests for the compile audit stream (issue #2231).

The report sidecar (`<artifact>.report.json`) carries the machine-readable
notes: fence notes naming the stable PS-code, the unit, the span and the
rewrite guidance, and plane notes naming every island-planned unit no fence
covers. The stream emits on the island success path and on the strict fence
path alike, so an agent reads why a compile refused without parsing stderr.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

FALLBACK_FLAGS = ("--fallback=cpython", "--allow-host-libpython")

FENCING_SCRIPT = """import sys


def main() -> int:
    data = eval("1 + 1")
    print(data)
    return 0


sys.exit(main())
"""

CLEAN_SCRIPT = """import sys


def main() -> int:
    print(2)
    return 0


sys.exit(main())
"""


def _run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=240,
    )


def _compile(tmp_path: Path, source_text: str, name: str, *flags: str) -> subprocess.CompletedProcess[str]:
    src = tmp_path / f"{name}.py"
    src.write_text(source_text, encoding="utf-8")
    binary = tmp_path / f"{name}_bin"
    return _run_cli("compile", str(src), *flags, "--emit", "bin", "-o", str(binary), cwd=tmp_path)


def _report(tmp_path: Path, name: str) -> dict:
    return json.loads((tmp_path / f"{name}_bin.report.json").read_text(encoding="utf-8"))


def test_island_compile_names_every_islanded_unit(tmp_path: Path) -> None:
    comp = _compile(tmp_path, FENCING_SCRIPT, "isl", *FALLBACK_FLAGS)
    assert comp.returncode == 0, comp.stderr
    notes = _report(tmp_path, "isl")["notes"]
    kinds = [note["kind"] for note in notes]
    assert "fence" in kinds
    # The islanded `main` has no fence of its own (its body never probed);
    # the plane note is what names it in the stream.
    plane_units = [note["unit"] for note in notes if note["kind"] == "plane"]
    assert "main" in plane_units
    for note in notes:
        assert note["severity"] == "note"
        assert note["guidance"]
        if note["kind"] == "fence":
            assert note["code"].startswith("PS")
            assert note["span"]["file"].endswith("isl.py")


def test_island_notes_dedupe_replayed_fences(tmp_path: Path) -> None:
    comp = _compile(tmp_path, FENCING_SCRIPT, "dup", *FALLBACK_FLAGS)
    assert comp.returncode == 0, comp.stderr
    notes = _report(tmp_path, "dup")["notes"]
    keys = [
        (note.get("code"), note.get("message"), note.get("unit"), json.dumps(note.get("span")))
        for note in notes
        if note["kind"] == "fence"
    ]
    assert len(keys) == len(set(keys))


def test_strict_compile_writes_the_audit_on_the_fence_path(tmp_path: Path) -> None:
    comp = _compile(tmp_path, FENCING_SCRIPT, "strict", "--strict")
    assert comp.returncode == 3
    report = _report(tmp_path, "strict")
    assert report["outcome"] == "fences"
    notes = report["notes"]
    assert notes
    assert all(note["kind"] == "fence" for note in notes)
    eval_notes = [note for note in notes if "eval" in note["message"]]
    assert eval_notes, "the eval fence is the root cause and must be named"
    note = eval_notes[0]
    assert note["code"] == "PS2002"
    assert note["unit"] == "main"
    assert note["plane"] == "island"


def test_clean_compile_carries_no_notes(tmp_path: Path) -> None:
    comp = _compile(tmp_path, CLEAN_SCRIPT, "clean")
    assert comp.returncode == 0, comp.stderr
    assert _report(tmp_path, "clean")["notes"] == []
