# SPDX-License-Identifier: Apache-2.0
"""list.reverse swaps every fixed-width cell shape in place."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_reverse_class_and_nested_list_elements(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "reverse_objects.py",
        """
class Token:
    value: int

    def __init__(self, value: int) -> None:
        self.value = value


def main() -> int:
    tokens: list[Token] = [Token(1), Token(2), Token(3)]
    tokens.reverse()
    rows: list[list[float]] = [[1.0], [2.0], [3.0]]
    rows.reverse()
    empty: list[Token] = []
    empty.reverse()
    print(tokens[0].value, tokens[1].value, tokens[2].value)
    print(rows[0][0], rows[1][0], rows[2][0])
    print(len(empty))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
