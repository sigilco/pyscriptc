# SPDX-License-Identifier: Apache-2.0
"""hasattr over module objects folds statically (issue #1862).

A static binary's module surface cannot change at runtime, so the probe
answer is a compile-time constant: the folding is byte-exact by
construction. The differential probe `probes/differential/hasattr_module.py`
is the byte-exact row: the answer matches the CPython oracle for every
member the lowered surface carries, which is every member a compiling
program can use.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import run_cli, write_case

ROOT = Path(__file__).resolve().parents[1]


def _run_both(tmp_path: Path, name: str, source: str) -> tuple[str, str]:
    path = write_case(tmp_path, f"{name}.py", source)
    binary = tmp_path / f"{name}.bin"
    built = run_cli("compile", str(path), "--emit", "bin", "-o", str(binary))
    assert built.returncode == 0, built.stderr
    compiled = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
    assert compiled.returncode == 0, compiled.stderr
    cpython = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=60)
    assert cpython.returncode == 0, cpython.stderr
    return compiled.stdout, cpython.stdout


@pytest.mark.linux_container
def test_module_probes_match_the_oracle(tmp_path: Path) -> None:
    probe = (ROOT / "probes" / "differential" / "hasattr_module.py").read_text(encoding="utf-8")
    compiled, cpython = _run_both(tmp_path, "hasattrmod", probe)
    assert compiled == cpython


@pytest.mark.linux_container
def test_capability_guards_take_the_right_branch(tmp_path: Path) -> None:
    """The guard shape the fold exists for: the probe picks the branch."""
    source = "\n".join(
        [
            "import os",
            "",
            "if hasattr(os, 'getcwd'):",
            "    print('cwd branch:', len(os.getcwd()) > 0)",
            "else:",
            "    print('fallback branch')",
            "",
            "if hasattr(os, 'xyzzy_missing'):",
            "    print('impossible branch')",
            "else:",
            "    print('negative branch taken')",
            "",
        ]
    )
    compiled, cpython = _run_both(tmp_path, "capguard", source)
    assert compiled == cpython
    assert "cwd branch: True" in compiled
    assert "negative branch taken" in compiled


@pytest.mark.linux_container
def test_instance_hasattr_still_answers(tmp_path: Path) -> None:
    """The instance path is untouched: class members still probe."""
    source = "\n".join(
        [
            "class Point:",
            "    def __init__(self, x: int) -> None:",
            "        self.x = x",
            "",
            "p = Point(3)",
            "print('x:', hasattr(p, 'x'))",
            "print('y:', hasattr(p, 'y'))",
            "",
        ]
    )
    compiled, cpython = _run_both(tmp_path, "insthasattr", source)
    assert compiled == cpython
