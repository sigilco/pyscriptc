"""Mixed-type and/or in value position fences (#1706): the join degrades the
deciding operand to bool, which CPython does not do, and the IR cannot
represent the operand union yet (epic E3c). The honest positions compose:
conditions, the bool(...) wrap and the bool-annotated slot.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, write_case


def test_mixed_or_in_value_position_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    x: str = '42'",
            "    print(int(x or 0))",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bo_value.py", source)
    got = compile_run(tmp_path, path, "run", extra=["--skip-check"])
    assert got.returncode != 0
    assert "mixed-type and/or in value position" in got.stderr
    assert "tagged unions" in got.stderr


def test_mixed_or_in_condition_composes(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    x: str = '42'",
            "    if x or 0:",
            "        print('cond')",
            "    print(bool(x or 0))",
            "    v: bool = x or 0",
            "    print(v)",
            "    y: str = x or 'fb'",
            "    print(y)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bo_cond.py", source)
    got = compile_run(tmp_path, path, "run", extra=["--skip-check"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == "cond\nTrue\nTrue\n42\n0\n"


def test_same_type_or_in_value_position_unchanged(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    x: str = '42'",
            "    print(x or 'fb')",
            "    n: int = 0",
            "    print(n or 7)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "bo_same.py", source)
    got = compile_run(tmp_path, path, "run", extra=["--skip-check"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == "42\n7\n0\n"
