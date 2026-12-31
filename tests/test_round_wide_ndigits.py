# SPDX-License-Identifier: Apache-2.0
"""round accepts negative and wide positive float ndigits."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_round_wide_ndigits_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "round_wide_ndigits.py",
        """
def digits() -> int:
    print("digits")
    return -2


def main() -> int:
    print(repr(round(123.4, -1)))
    print(repr(round(125.0, -2)))
    print(repr(round(150.0, -2)))
    print(repr(round(250.0, -2)))
    print(repr(round(350.0, -2)))
    print(repr(round(500.0, -3)))
    print(repr(round(1500.0, -3)))
    print(repr(round(-123.4, -3)))
    print(repr(round(999.0, digits())))
    print(repr(round(0.999, 1)))
    print(repr(round(0.05, 1)))
    print(repr(round(2.675, 2)))
    print(repr(round(1.4e-315, 315)))
    print(repr(round(1e-320, 324)))
    print(repr(round(123.456, 324)))
    print(repr(round(1e300, 400)))
    print(repr(round(123.4, -400)))
    print(repr(round(123.4, -401)))
    print(repr(round(-123.4, -400)))
    print(repr(round(5e-324, -324)))
    print(repr(round(-5e-324, -324)))
    print(repr(round(1e307, -308)))
    print(repr(round(5e307, -308)))
    print(repr(round(9.99e307, -308)))
    print(repr(round(1e308, -309)))
    print(repr(round(-1e308, -309)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


@needs_zig
def test_round_wide_ndigits_nonfinite_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "round_wide_ndigits_nonfinite.py",
        """
def main() -> int:
    print(repr(round(float("inf"), -1)))
    print(repr(round(float("-inf"), 2)))
    print(repr(round(float("nan"), 324)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


@needs_zig
def test_round_wide_ndigits_overflow_error(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "round_wide_ndigits_overflow.py",
        """
def main() -> int:
    print("before")
    print(repr(round(1.7e308, -308)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode != 0
    assert got.stdout == "before\n"
    assert got.stderr == "OverflowError: rounded value too large to represent\n"
