"""The cascade partition is file-scoped and shared (#1866 pieces b and c).

A consequence only attaches to a root raised in the same file: a same-named
binding in another module is a different name resolution entirely, and the
cross-file attachment used to swallow independent roots. The coverage pass
runs the same partition the compile output collapses through, so its
headline counts split roots from derived symptoms instead of the family-only
approximation.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from pyscriptc.lower import _partition_cascade


def _fence(code: str, message: str, file: str, line: int) -> dict:
    return {"code": code, "message": message, "span": {"file": file, "line": line, "col": 1}}


_SOURCE_A = "import os\n\ndata = open('x')\n\n\ndef use_it() -> None:\n    print(data)\n"



def _read_source_a(_file: object) -> str:
    return _SOURCE_A


def test_same_file_consequence_attaches() -> None:
    root = _fence("PS2002", "data binds inside the script body", "a.py", 3)
    symptom = _fence("PS2002", "data is not a local or parameter", "a.py", 7)
    parts = _partition_cascade([root, symptom], _read_source_a)
    assert len(parts) == 1
    assert parts[0][1] == [symptom]


def test_cross_file_symptom_stands_as_its_own_root() -> None:
    """The same message pair in different files is two roots: the name
    `data` in b.py does not resolve through a.py's binding at all."""
    root = _fence("PS2002", "data binds inside the script body", "a.py", 3)
    symptom = _fence("PS2002", "data is not a local or parameter", "b.py", 7)
    parts = _partition_cascade([root, symptom], _read_source_a)
    assert len(parts) == 2
    assert parts[0][1] == []
    assert parts[1][1] == []


def test_coverage_marks_the_cascade_symptom_derived(tmp_path: Path) -> None:
    """Piece (c): the coverage report derives the use-site symptom onto the
    binding-site root, and the summary's root count drops the symptom."""
    case = tmp_path / "casc.py"
    case.write_text(
        "import argparse\n"
        "\n"
        "parser = argparse.ArgumentParser()\n"
        "power = parser.parse_args\n"
        "\n"
        "def use_it() -> None:\n"
        "    print(parser)\n"
        "    print(power)\n"
        "\n"
        "use_it()\n"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "coverage", str(case), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    by_message = {f["message"]: f for f in report["fences"]}
    symptom = next((m for m in by_message if "is not a local or parameter" in m), None)
    assert symptom is not None, [f["message"] for f in report["fences"]]
    assert by_message[symptom]["derived"] is True
    summary = report["summary"]
    assert summary["rootFences"] < summary["fences"]
