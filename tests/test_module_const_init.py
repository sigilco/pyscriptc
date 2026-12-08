# SPDX-License-Identifier: Apache-2.0
"""Module-level constant initializers evaluate once at module init (#1655).

A stored module constant reifies at each read and emits no runtime
initializer, so a potentially-raising initializer the fold declined
vanished with its effects when the name was never read. CPython runs the
module body at import: the expression evaluates once at init. The
committed differential probe `probes/differential/module_const_effects.py`
pins the byte-comparable ordering; the raising exits assert the lane's
uncaught-raise contract (exit 1, the exception class on stderr).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT, write_case
from tests.test_runtime_divergences import compile_and_run

ZIG = shutil.which("zig") is not None
PROBE = ROOT / "probes" / "differential" / "module_const_effects.py"
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def _oracle() -> str:
    pinned = Path.home() / ".local/share/uv/python"
    candidates = sorted(pinned.glob("cpython-3.14.*-*/bin/python3"))
    if candidates:
        return str(candidates[-1])
    return sys.executable


def _compile(tmp_path: Path, name: str, source: str) -> Path:
    path = write_case(tmp_path, name, source)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--emit",
            "bin",
            "-o",
            str(tmp_path / (name + ".bin")),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise AssertionError(f"compile failed:\n{proc.stderr.decode('utf-8', 'replace')}")
    return tmp_path / (name + ".bin")


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_unread_raising_division_raises_at_init(tmp_path: Path) -> None:
    binary = _compile(tmp_path, "unread.py", "den: int = 0\nx: int = 1 // den\nprint('after')\n")
    run = subprocess.run([str(binary)], capture_output=True, timeout=60)
    assert run.returncode == 1
    assert b"ZeroDivisionError" in run.stderr
    assert b"after" not in run.stdout


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_init_ordering_against_module_body(tmp_path: Path) -> None:
    source = "print('first')\nden: int = 0\nx: int = 1 // den\nprint('after')\n"
    binary = _compile(tmp_path, "order.py", source)
    run = subprocess.run([str(binary)], capture_output=True, timeout=60)
    assert run.returncode == 1
    assert run.stdout == b"first\n"
    assert b"ZeroDivisionError" in run.stderr


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_modulo_by_zero_raises_at_init(tmp_path: Path) -> None:
    binary = _compile(tmp_path, "mod.py", "den: int = 0\nm: int = 7 % den\nprint('after')\n")
    run = subprocess.run([str(binary)], capture_output=True, timeout=60)
    assert run.returncode == 1
    assert b"ZeroDivisionError" in run.stderr


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_read_raising_division_raises_before_the_read(tmp_path: Path) -> None:
    source = "den: int = 0\nx: int = 1 // den\nprint('after')\nprint(x)\n"
    binary = _compile(tmp_path, "read.py", source)
    run = subprocess.run([str(binary)], capture_output=True, timeout=60)
    assert run.returncode == 1
    assert b"after" not in run.stdout


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    source = PROBE.read_text(encoding="utf-8")
    path = tmp_path / "probe.py"
    path.write_text(source, encoding="utf-8")
    got = compile_and_run(tmp_path, "probe.py", source)
    want = subprocess.run(
        [_oracle(), str(path)],
        capture_output=True,
        timeout=120,
        cwd=tmp_path,
    )
    assert got == (want.stdout, want.stderr, want.returncode)
