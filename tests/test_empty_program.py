# SPDX-License-Identifier: Apache-2.0
"""The empty program is a valid program (issue #2259).

A module with no `def` and no live top-level statement lowers to zero
functions, and that is correct: `pass` does nothing, a dead store is
dropped. CPython runs both with exit 0 and no output, so the compile
produces the no-op main rather than refusing with PS0001.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _run(source_text: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    src = tmp_path / "prog.py"
    src.write_text(source_text, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "run", str(src), "--skip-check"],
        capture_output=True,
        text=True,
        timeout=240,
    )


def test_pass_compiles_and_exits_zero(tmp_path: Path) -> None:
    comp = _run("pass\n", tmp_path)
    assert comp.returncode == 0, comp.stderr
    assert comp.stdout == ""


def test_dead_store_compiles_and_exits_zero(tmp_path: Path) -> None:
    comp = _run("x = 1\n", tmp_path)
    assert comp.returncode == 0, comp.stderr
    assert comp.stdout == ""


def test_comment_only_compiles_and_exits_zero(tmp_path: Path) -> None:
    comp = _run("# nothing but a comment\n", tmp_path)
    assert comp.returncode == 0, comp.stderr
    assert comp.stdout == ""
