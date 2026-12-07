"""The concrete-container dynamic box is fenced until copy-boxing lands (#1611).

A concrete list or dict stores raw element values where the dynamic sum's
container arms expect dynval cells, so the silent box read garbage (and
segfaulted the json writer). The box is sound exactly when the elements
already are dynamic values, which the positive cases pin.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def compile_case(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
    path = tmp_path / "case.py"
    path.write_text(source)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "llvm",
            "-o",
            str(tmp_path / "x.ll"),
        ],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )


def test_concrete_list_box_fences(tmp_path: Path) -> None:
    got = compile_case(tmp_path, "def probe() -> object:\n    ys: list[int] = [1, 2]\n    return ys\n")
    assert got.returncode == 3, got.stderr
    assert "a concrete list cannot box into the dynamic value sum" in got.stderr, got.stderr


def test_concrete_dict_box_fences(tmp_path: Path) -> None:
    got = compile_case(tmp_path, 'def probe() -> object:\n    d: dict[str, int] = {"a": 1}\n    return d\n')
    assert got.returncode == 3, got.stderr
    assert "a concrete dict cannot box into the dynamic value sum" in got.stderr, got.stderr


def test_int_keyed_dict_box_fences(tmp_path: Path) -> None:
    got = compile_case(tmp_path, "def probe() -> object:\n    d: dict[int, object] = {1: 2}\n    return d\n")
    assert got.returncode == 3, got.stderr
    assert "a non-str-keyed dict cannot box into the dynamic value sum" in got.stderr, got.stderr


def test_dynval_element_list_box_compiles(tmp_path: Path) -> None:
    got = compile_case(tmp_path, "def probe() -> object:\n    ys: list[object] = [1, 2]\n    return ys\n")
    assert got.returncode == 0, got.stderr


def test_dynval_value_dict_box_compiles(tmp_path: Path) -> None:
    got = compile_case(tmp_path, 'def probe() -> object:\n    d: dict[str, object] = {"a": 1}\n    return d\n')
    assert got.returncode == 0, got.stderr
