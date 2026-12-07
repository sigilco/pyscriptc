"""list() of a typed tuple copies the fields out in order (issue #1612)."""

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


def test_list_of_homogeneous_tuple_compiles(tmp_path: Path) -> None:
    got = compile_case(
        tmp_path,
        "def probe() -> int:\n    row: tuple[int, int] = (1, 2)\n    xs: list[int] = list(row)\n    return xs[1]\n",
    )
    assert got.returncode == 0, got.stderr


def test_list_of_heterogeneous_tuple_fences(tmp_path: Path) -> None:
    got = compile_case(
        tmp_path, 'def probe() -> int:\n    row: tuple[int, str] = (1, "a")\n    xs = list(row)\n    return 0\n'
    )
    assert got.returncode == 3, got.stderr
    assert "heterogeneous tuple" in got.stderr, got.stderr


def test_list_of_empty_tuple_fences(tmp_path: Path) -> None:
    got = compile_case(tmp_path, "def probe() -> int:\n    row: tuple[()] = ()\n    xs = list(row)\n    return 0\n")
    assert got.returncode == 3, got.stderr


def test_list_copy_is_independent(tmp_path: Path) -> None:
    src = (
        "def probe() -> int:\n    row: tuple[int, int] = (1, 2)\n"
        "    xs: list[int] = list(row)\n    xs.append(3)\n    return len(xs)\n"
    )
    got = compile_case(tmp_path, src)
    assert got.returncode == 0, got.stderr
