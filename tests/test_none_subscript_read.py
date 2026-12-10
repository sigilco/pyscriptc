# SPDX-License-Identifier: Apache-2.0
"""Issue #1702: direct Any-container reads compare with None dynamically."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli

PROBE = Path(__file__).resolve().parents[1] / "probes" / "differential" / "none_subscript_read.py"


def test_the_probe_compiles_and_matches_cpython(tmp_path: Path) -> None:
    out = str(tmp_path / "none_subscript_read")
    got = run_cli("compile", str(PROBE), "--run", "--emit", "bin", "-o", out)
    assert got.returncode == 0, got.stderr
    want = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(PROBE)], capture_output=True, text=True, check=True
    )
    assert got.stdout == want.stdout
    assert got.stderr == want.stderr
    assert got.returncode == want.returncode


def test_the_probe_source_pins_the_method_shapes() -> None:
    source = PROBE.read_text(encoding="utf-8")
    assert 'data["x"] is None' in source
    assert 'None is data["x"]' in source
    assert 'data["x"] is not None' in source
