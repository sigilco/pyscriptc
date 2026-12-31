# SPDX-License-Identifier: Apache-2.0
"""Zero-argument scalar constructors lower to their empty values."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_scalar_nullary_constructors_are_strict_native(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "scalar_nullary.py",
        """
def main() -> int:
    print(repr(int()))
    print(repr(float()))
    print(repr(str()))
    print(repr(bool()))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_unknown_scalar_constructor_keywords_still_fence() -> None:
    mod = lower_source("def probe() -> str:\n    return str(unknown=1)\n")
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS2003"
