# SPDX-License-Identifier: Apache-2.0
"""Scalar list element reads use the inline bounds-checked lane (issue #2677)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import ENV, ROOT, compile_run, write_case

ACCESS = "\n".join(
    [
        "def main() -> int:",
        "    xs: list[int] = [10, 20, 30]",
        "    fs: list[float] = [1.5, 2.5]",
        "    bs: list[bool] = [True, False]",
        "    total = xs[0] + xs[-1] + int(fs[-2] * 2.0)",
        "    if bs[0] and not bs[-1]:",
        "        total += 1",
        "    xs[1] = 9",
        "    return total + xs[1] + xs[-2]",
        "",
    ]
)


def _compile_with_mir(tmp_path: Path, path: Path, mir: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "build",
            str(path),
            "--run",
            "--call",
            "main",
            "--args",
            "[]",
            "-o",
            str(tmp_path / "main"),
        ],
        cwd=ROOT,
        env={**ENV, "PYSC_MIR": mir},
        capture_output=True,
        text=True,
        encoding="latin-1",
    )


def test_scalar_list_reads_inline_in_the_mir_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_access.py", ACCESS)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "62\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call void @ps_seq_get(" not in llvm
    assert "call void @ps_seq_index_error()" in llvm


def test_scalar_list_reads_inline_in_the_direct_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_access.py", ACCESS)
    got = _compile_with_mir(tmp_path, path, "0")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "62\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call void @ps_seq_get(" not in llvm
    assert "call void @ps_seq_index_error()" in llvm


def test_inline_read_keeps_the_index_error_contract(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    xs: list[int] = [1]",
            "    return xs[5]",
            "",
        ]
    )
    path = write_case(tmp_path, "oob.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 1
    assert got.stderr.strip() == "IndexError: list index out of range"
