# SPDX-License-Identifier: Apache-2.0
"""Statically wrong int bases raise CPython's catchable TypeError."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


_SOURCE = """
def text() -> str:
    print("text")
    return "0"


def base() -> float:
    print("base")
    return 5.5


def flag() -> bool:
    print("flag")
    return True


def left() -> float:
    print("left")
    return 5.5


def right() -> float:
    print("right")
    return 6.5


def main() -> int:
    try:
        int(text(), base())
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", 5.0)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", base="x")
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", None)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    xs: list[int] = []
    try:
        int("0", xs)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    d: dict[str, int] = {}
    try:
        int("0", d)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", bytearray(b"0"))
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", b"10")
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int(text(), left() if flag() else right())
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    return 0
"""


@needs_zig
def test_int_base_bad_type_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "int_base_bad_type.py", _SOURCE)
    got = compile_run(tmp_path, path, "main", extra=["--skip-check", "--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert got.stdout.startswith("text\nbase\nraise-hit\n")
    assert "text\nflag\nleft\nraise-hit\n" in got.stdout
    assert got.stdout.count("raise-hit\n") == 9


def test_int_base_bad_type_shape_fences() -> None:
    mod = lower_source("def probe() -> int:\n    return int('0', 5.5)\n")
    assert not mod["fences"]

    mod = lower_source("def probe() -> int:\n    return int('0', True)\n")
    assert mod["fences"]
    assert "int base is int" in mod["fences"][0]["message"]
