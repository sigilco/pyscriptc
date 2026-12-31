# SPDX-License-Identifier: Apache-2.0
"""round accepts exact None ndigits spellings as the omitted form."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_round_none_ndigits_is_strict_native(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "round_none_ndigits.py",
        """
def number() -> float:
    print("number")
    return 1.78


def none_ndigits() -> None:
    print("none")
    return None


def main() -> int:
    print(repr(round(number(), none_ndigits())))
    print(repr(round(number(), ndigits=none_ndigits())))
    print(repr(round(ndigits=none_ndigits(), number=number())))
    print(repr(round(number(), ndigits=1)))
    print(repr(round(3, None)))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_round_unsupported_keyword_spellings_still_fence() -> None:
    for source in (
        "def probe() -> float:\n    return round(1.2, unknown=1)\n",
        "def probe() -> float:\n    return round(1.2, 2, ndigits=3)\n",
    ):
        mod = lower_source(source)
        assert mod["fences"], source
        assert mod["fences"][0]["code"] in {"PS2002", "PS2003"}


def test_round_non_int_non_none_ndigits_still_fences() -> None:
    mod = lower_source("def probe() -> float:\n    return round(1.2, '1')\n")
    assert mod["fences"]
    assert mod["fences"][0]["code"] == "PS1003"
