"""Enum members fold computed constants through the compile-time evaluator (#1774).

`COMPUTED = 2 * 3` in an enum body is a constant the algebra already
proves; `B = A + 1` reads the member the body already spelled, the
class-body namespace CPython executes; `BASED = BASE + 1` reads a module
constant. Anything else keeps the member fence.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

PROGRAM = """from enum import IntEnum, StrEnum

BASE = 100


class Code(IntEnum):
    OK = 200
    BASED = BASE + 1
    COMPUTED = 2 * 3
    DERIVED = OK + 1


class Name(StrEnum):
    ALPHA = "a" + "b"
    BETA = ALPHA + "c"


def values() -> int:
    return int(Code.OK) + int(Code.BASED) + int(Code.COMPUTED) + int(Code.DERIVED)


def names() -> str:
    return Name.ALPHA.value + Name.BETA.value
"""


def test_computed_members_match_the_cpython_oracle(tmp_path: Path) -> None:
    path = write_case(tmp_path, "enumcomp.py", PROGRAM)
    for func in ("values", "names"):
        got = compile_run(tmp_path, path, func)
        assert got.returncode == 0, got.stderr
        assert got.stdout == oracle(path, func)


def test_auto_reads_the_computed_value(tmp_path: Path) -> None:
    # CPython's auto counter takes the largest value spelled so far, and a
    # computed member spells one: auto after it counts from the fold.
    source = """from enum import IntEnum, auto


class Code(IntEnum):
    A = 2 * 3
    B = auto()


def value() -> int:
    return int(Code.B)
"""
    path = write_case(tmp_path, "enumauto.py", source)
    got = compile_run(tmp_path, path, "value")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "value")


def test_unproven_member_still_fences(tmp_path: Path) -> None:
    source = """from enum import IntEnum


def make() -> int:
    return 5


class Code(IntEnum):
    A = make()
"""
    path = write_case(tmp_path, "enumbad.py", source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "enumbad.ll"))
    assert got.returncode != 0
    assert "integer constant" in got.stderr + got.stdout
