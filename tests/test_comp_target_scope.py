# SPDX-License-Identifier: Apache-2.0
"""Comprehension targets are scoped to the comprehension (issue #1627).

A sibling comprehension reuses the target name at a different type, an
outer binding of the same name survives the comprehension untouched,
and a nested comprehension shadows the outer target. The differential
probe `probes/differential/comprehension_target_scope.py` is the
byte-exact row; the tests here replay the collision shapes.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container
def test_sibling_comprehensions_reuse_the_target_name(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sibling.py",
        "\n".join(
            [
                "def run() -> int:",
                "    matches: list[tuple[str, str]] = [('1', 'a'), ('2', 'b')]",
                "    numbers = [int(number) for number, _ in matches]",
                "    repeated = sorted([number for number in numbers if number > 0])",
                "    print(repeated)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


@pytest.mark.linux_container
def test_outer_binding_survives_and_nested_shadows(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "nested.py",
        "\n".join(
            [
                "def run() -> int:",
                "    word: str = 'outer'",
                "    letters = [ch for ch in 'ab']",
                "    print(word, letters)",
                "    rows = [[ch for ch in word] for word in ('xy', 'z')]",
                "    print(rows)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")
