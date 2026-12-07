"""__file__ freezes the source's absolute compile-time path."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

_PROBE = r"""
from pathlib import Path


def run() -> int:
    print("name", Path(__file__).name)
    print("abs", Path(__file__).is_absolute())
    print("suffix", Path(__file__).suffix)
    return 0
"""


def test_dunder_file_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "dunder_file.py", _PROBE)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
    assert "name dunder_file.py" in got.stdout
    assert "abs True" in got.stdout
