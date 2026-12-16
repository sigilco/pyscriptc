"""Dataclass default expressions fold through the compile-time evaluator (#1774).

`x: int = BASE + 5` is a constant the algebra already proves, so the field
takes the folded const exactly as if the user had written the literal.
Shapes the algebra refuses keep the ordinary lowering path and its fences.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

PROGRAM = """from dataclasses import dataclass

BASE: int = 10
STEP = 3


@dataclass
class Cfg:
    x: int = BASE + 5
    y: int = STEP * 2
    z: int = 1 + 2 * 3
    w: str = "ab" + "cd"


def folded() -> int:
    c = Cfg()
    return c.x * 1000 + c.y * 100 + c.z * 10 + len(c.w)


def explicit() -> int:
    return Cfg(1, 2, 3, "q").y
"""


def test_default_expressions_match_the_cpython_oracle(tmp_path: Path) -> None:
    path = write_case(tmp_path, "dcfold.py", PROGRAM)
    for func in ("folded", "explicit"):
        got = compile_run(tmp_path, path, func)
        assert got.returncode == 0, got.stderr
        assert got.stdout == oracle(path, func)


def test_negative_and_nested_expression_defaults(tmp_path: Path) -> None:
    source = """from dataclasses import dataclass

BASE = 4


@dataclass
class Cfg:
    x: int = -BASE
    y: int = (BASE + 1) * (BASE - 1)


def folded() -> int:
    c = Cfg()
    return c.x * 100 + c.y
"""
    path = write_case(tmp_path, "dcneg.py", source)
    got = compile_run(tmp_path, path, "folded")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "folded")


def test_unrefusable_default_still_fences(tmp_path: Path) -> None:
    # A shape the algebra cannot prove keeps the ordinary fence.
    source = """from dataclasses import dataclass


@dataclass
class Cfg:
    x: int = int("5")
"""
    path = write_case(tmp_path, "dcbad.py", source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "dcbad.ll"))
    assert got.returncode != 0
    assert "PS2002" in got.stderr + got.stdout or "PS2001" in got.stderr + got.stdout


def test_resolution_scope_is_module_constants_only(tmp_path: Path) -> None:
    # A name that is not a module constant does not fold: the ordinary path
    # decides it, and a bare unknown name fences exactly as before.
    source = """from dataclasses import dataclass


def make() -> int:
    return 5


@dataclass
class Cfg:
    x: int = make() + 1
"""
    path = write_case(tmp_path, "dccall.py", source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "dccall.ll"))
    assert got.returncode != 0
