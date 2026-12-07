"""Copy-boxing concrete containers into the dynamic value sum (issue #1611).

A concrete list or dict stores raw element values where the dynamic sum's
container arms expect dynval cells, so the box copies: the runtime walks
the concrete layout at the static stride and builds a container of cells.
Scalar and str elements copy; nested concrete containers and non-str keys
stay fenced, and the zero-copy dynval-element cases are unchanged.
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


def test_scalar_list_box_compiles(tmp_path: Path) -> None:
    for typ in ("int", "float", "bool", "str"):
        got = compile_case(tmp_path, f"def probe() -> object:\n    ys: list[{typ}] = []\n    return ys\n")
        assert got.returncode == 0, f"{typ}\n{got.stderr}"


def test_scalar_value_dict_box_compiles(tmp_path: Path) -> None:
    # dict[str, bool] is a separate pre-existing fence: bool dict values do
    # not lower at all, so there is nothing to copy-box.
    for typ in ("int", "float", "str"):
        got = compile_case(tmp_path, f"def probe() -> object:\n    d: dict[str, {typ}] = {{}}\n    return d\n")
        assert got.returncode == 0, f"{typ}\n{got.stderr}"


def test_nested_concrete_list_box_fences(tmp_path: Path) -> None:
    got = compile_case(tmp_path, "def probe() -> object:\n    ys: list[list[int]] = [[1]]\n    return ys\n")
    assert got.returncode == 3, got.stderr
    assert "a list of list cannot box into the dynamic value sum" in got.stderr, got.stderr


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
