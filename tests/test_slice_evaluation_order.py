"""A slice object evaluates before its bounds, as CPython does."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, write_case

_PROBE = """
def mark(n: int) -> int:
    print("mark", n)
    return n


def text() -> str:
    print("text")
    return "abcdef"


def items() -> list[int]:
    print("items")
    return [10, 20, 30]


def probe() -> int:
    total = 0
    if text()[mark(1):mark(4)] == "bcd":
        total += 1
    xs: list[int] = items()[mark(1):mark(3)]
    total += len(xs) * 10 + xs[0]
    return total
"""

_EXPECTED = "text\nmark 1\nmark 4\nitems\nmark 1\nmark 3\n41\n"


def test_slice_object_runs_before_side_effecting_bounds(tmp_path: Path) -> None:
    path = write_case(tmp_path, "slice_order.py", _PROBE)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _EXPECTED
