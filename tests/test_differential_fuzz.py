# SPDX-License-Identifier: Apache-2.0
"""Generator pins for the differential fuzz grammar."""

import ast

from scripts.differential_fuzz import generate_program


def test_seed_136_carries_the_widened_shapes() -> None:
    program = generate_program(136)
    ast.parse(program)
    assert ": tuple[int, int, int]" in program
    assert ": set[str]" in program
    assert ": set[int]" in program
    assert "continue" in program
    assert "break" in program


def test_seed_9_carries_for_loop_control() -> None:
    program = generate_program(9)
    ast.parse(program)
    assert "for lx" in program
    assert "continue" in program
    assert "break" in program
