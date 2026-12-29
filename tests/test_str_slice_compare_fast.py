# SPDX-License-Identifier: Apache-2.0
"""Step-1 str slice equality uses the non-materializing lane (issue #2677)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import ENV, ROOT, compile_run, write_case

COMPARE = "\n".join(
    [
        "def main() -> int:",
        "    s: str = 'abcdef'",
        "    u: str = 'aé😀b€𐍈c'",
        "    total = 0",
        "    if s[1:4] == 'bcd':",
        "        total += 1",
        "    if s[-3:] == 'def':",
        "        total += 2",
        "    if u[1:5] == 'é😀b€':",
        "        total += 4",
        "    if u[1:5] != 'é😀b':",
        "        total += 8",
        "    return total",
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


def test_step_one_slice_compare_avoids_the_copy_in_the_mir_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "slice_compare.py", COMPARE)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "15\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call i32 @ps_str_slice_eq(" in llvm
    assert "call void @ps_str_slice(" not in llvm


def test_step_one_slice_compare_avoids_the_copy_in_the_direct_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "slice_compare.py", COMPARE)
    got = _compile_with_mir(tmp_path, path, "0")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "15\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call i32 @ps_str_slice_eq(" in llvm
    assert "call void @ps_str_slice(" not in llvm


def test_stepped_slice_compare_keeps_the_copying_path(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    s: str = 'abcdef'",
            "    if s[::2] == 'ace':",
            "        return 1",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "stepped_compare.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "1\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call void @ps_str_slice(" in llvm
    assert "call i32 @ps_str_slice_eq(" not in llvm
