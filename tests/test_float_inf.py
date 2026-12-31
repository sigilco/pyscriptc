"""float() of an inf or nan spelling is the float const math.inf / math.nan already use.

The probe prints four digits: inf equals math.inf, -inf is below zero, inf is
above 1, and another accepted spelling equals math.inf.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, run_cli, write_case

_PROBE = """
import math

def probe() -> str:
    same: int = 0
    if float("inf") == math.inf:
        same = 1
    neg: int = 0
    if float("-inf") < 0.0:
        neg = 1
    above: int = 0
    if float("inf") > 1.0:
        above = 1
    spelled: int = 0
    if float(" +Infinity ") == math.inf:
        spelled = 1
    return str(same) + str(neg) + str(above) + str(spelled)


def nan_probe() -> str:
    raw: int = 0
    if math.isnan(float("nan")):
        raw = 1
    titled: int = 0
    if math.isnan(float("NaN")):
        titled = 1
    known: int = 0
    if math.isnan(math.nan):
        known = 1
    return str(raw) + str(titled) + str(known)


def from_int() -> int:
    hit: int = 0
    if float(2) == 2.0:
        hit = 1
    return hit
"""


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_float_inf_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "inf.py", _PROBE)
    for func, expected in (("probe", "1111"), ("nan_probe", "111"), ("from_int", "1")):
        got = compile_run(tmp_path, path, func)
        assert got.returncode == 0, f"{func}\n{got.stderr}"
        assert got.stdout == oracle(path, func)
        assert got.stdout.strip() == expected


def test_float_bytes_matches_cpython(tmp_path: Path) -> None:
    source = """
def probe() -> str:
    first: float = float(b"12.3")
    spaced: float = float(b"  -1.25e2  ")
    underscored: float = float(b"1_2.3_4")
    text_underscored: float = float("1_2.3_4")
    hit: int = 0
    try:
        float(b"junk")
    except ValueError:
        hit = 1
    space_hit: int = 0
    try:
        float(b"\\x1c1\\x1c")
    except ValueError:
        space_hit = 1
    parts: str = repr(first) + "|" + repr(spaced)
    parts = parts + "|" + repr(underscored) + "|" + repr(text_underscored)
    return parts + "|" + str(hit) + str(space_hit)
"""
    path = write_case(tmp_path, "float_bytes.py", source)
    got = compile_run(tmp_path, path, "probe", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "12.3|-125.0|12.34|12.34|11"


def test_float_bytearray_matches_cpython(tmp_path: Path) -> None:
    source = """
def probe() -> str:
    raw = bytearray(b"12.3")
    first: float = float(raw)
    raw[0] = 55
    spaced: float = float(bytearray(b"\\t-1.25e2\\n"))
    hit: int = 0
    try:
        float(bytearray(b"junk"))
    except ValueError:
        hit = 1
    space_hit: int = 0
    try:
        float(bytearray(b"\\x1c1\\x1c"))
    except ValueError:
        space_hit = 1
    empty_hit: int = 0
    try:
        float(bytearray())
    except ValueError:
        empty_hit = 1
    parts: str = repr(first) + "|" + repr(spaced)
    return parts + "|" + str(hit) + str(space_hit) + str(empty_hit)
"""
    path = write_case(tmp_path, "float_bytearray.py", source)
    got = compile_run(tmp_path, path, "probe", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "12.3|-125.0|111"


def test_float_memoryview_matches_cpython(tmp_path: Path) -> None:
    source = """
def source() -> bytes:
    print("source")
    return b"  +1_2.5e2\\t"


def probe() -> str:
    first: float = float(memoryview(b"12.3"))
    made: float = float(memoryview(source()))
    raw = bytearray(b"-1.25e2")
    mutable: float = float(memoryview(raw))
    raw[0] = 43
    underscored: float = float(memoryview(bytearray(b"1_2.3_4")))
    hit: int = 0
    try:
        float(memoryview(b"junk"))
    except ValueError:
        hit = 1
    empty_hit: int = 0
    try:
        float(memoryview(bytearray()))
    except ValueError:
        empty_hit = 1
    parts: str = repr(first) + "|" + repr(made) + "|" + repr(mutable)
    parts = parts + "|" + raw.decode() + "|" + repr(underscored)
    return parts + "|" + str(hit) + str(empty_hit)
"""
    path = write_case(tmp_path, "float_memoryview.py", source)
    got = compile_run(tmp_path, path, "probe", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "source\n12.3|1250.0|-125.0|+1.25e2|12.34|11"


def test_float_inf_stays_fenced(tmp_path: Path) -> None:
    cases = [
        (
            "list.py",
            "def probe() -> float:\n    return float([1])\n",
            "float is not lowered for these arguments",
        ),
        (
            "str_memoryview.py",
            "def probe() -> float:\n    return float(memoryview('1.5'))\n",
            "memoryview float conversions are lowered for bytes or bytearray sources",
        ),
    ]
    for name, source, text in cases:
        path = write_case(tmp_path, name, source)
        got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / f"{name}.ll"))
        assert got.returncode == 3, f"{name}\n{got.stderr}"
        assert text in got.stderr, f"{name}\n{got.stderr}"
