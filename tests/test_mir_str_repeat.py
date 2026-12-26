# SPDX-License-Identifier: Apache-2.0
"""MIR admission for dynamic str repetition."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

_SOURCE = """
def expand(base: str, count: int) -> str:
    return base * count


def expand_literal(count: int) -> str:
    return "ab" * count


def main() -> None:
    print(expand("ab", 3))
    print(len(expand_literal(2)))


main()
"""


def _compile(path: Path, emit: str, out: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--skip-check", "--emit", emit, "-o", str(out)],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )


def test_dynamic_str_repeat_enters_the_mir_lane(tmp_path: Path) -> None:
    src = tmp_path / "repeat.py"
    src.write_text(_SOURCE, encoding="utf-8")
    out = tmp_path / "repeat.mir"
    proc = _compile(src, "mir", out)
    assert proc.returncode == 0, proc.stderr
    text = out.read_text(encoding="utf-8")
    assert "call @rt:ps_str_repeat" in text
    assert "skipped (direct path)" not in text


def test_mir_str_repeat_uses_the_buf_out_abi(tmp_path: Path) -> None:
    src = tmp_path / "repeat.py"
    src.write_text(_SOURCE, encoding="utf-8")
    out = tmp_path / "repeat.ll"
    proc = _compile(src, "llvm", out)
    assert proc.returncode == 0, proc.stderr
    text = out.read_text(encoding="utf-8")
    assert "declare void @ps_str_repeat(i64, ptr, i64, ptr)" in text
    assert "call void @ps_str_repeat(" in text
    assert "call %ps.str @ps_str_repeat" not in text
