# SPDX-License-Identifier: Apache-2.0
"""Integer round with explicit ndigits is exact half-even decimal rounding."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


_SOURCE = """
def number() -> int:
    print("number")
    return 1234567


def digits() -> int:
    print("digits")
    return -3


def main() -> int:
    print(round(1234567, -3))
    print(round(123, 0), round(123, 1), round(123, 30))
    print(round(5, -1), round(15, -1), round(25, -1))
    print(round(-5, -1), round(-15, -1), round(-25, -1))
    print(round(150, -2), round(250, -2), round(-150, -2), round(-250, -2))
    print(round(4999999999999999999, -19))
    print(round(5000000000000000000, -19))
    print(round(-5000000000000000000, -19))
    print(round(9223372036854775807, -18))
    print(round(-9223372036854775807 - 1, -18))
    print(round(123, -20), round(123, -100))
    print(round(number(), digits()))
    print(round(ndigits=digits(), number=number()))
    print(round(123, ndigits=digits()))
    return 0
"""


@needs_zig
def test_round_int_ndigits_match_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "round_int_ndigits.py", _SOURCE)
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert "1235000\n" in got.stdout
    assert "0 20 20\n" in got.stdout
    assert "0 -20 -20\n" in got.stdout
    assert "digits\nnumber\n" in got.stdout


@needs_zig
def test_round_int_ndigits_i64_overflow_is_not_wrapped(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "round_int_ndigits_overflow.py",
        """
def main() -> int:
    print("before")
    print(round(9223372036854775807, -1))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode != 0
    assert got.stdout == "before\n"
    assert "OverflowError" in got.stderr


def test_round_int_ndigits_shape_fences() -> None:
    mod = lower_source("def probe() -> int:\n    return round(123, 1.5)\n")
    assert mod["fences"]
    assert "round ndigits is int or None" in mod["fences"][0]["message"]

    mod = lower_source("def probe() -> int:\n    return round('123', -1)\n")
    assert mod["fences"]
    assert "round argument is int or float" in mod["fences"][0]["message"]
