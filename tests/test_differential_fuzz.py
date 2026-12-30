# SPDX-License-Identifier: Apache-2.0
"""Generator pins for the differential fuzz grammar."""

import ast

from scripts.differential_fuzz import generate_program


def _program(seed: int) -> str:
    program = generate_program(seed)
    ast.parse(program)
    return program


def test_seed_50_carries_tuple_and_set_shapes() -> None:
    program = _program(50)
    assert ": tuple[int, int, int]" in program
    assert ": set[str]" in program


def test_seed_19_carries_for_loop_control() -> None:
    program = _program(19)
    assert "for lx" in program
    assert "continue" in program
    assert "break" in program
    assert ": tuple[int, int, int]" in program


def test_seed_23_carries_iteration_adapters() -> None:
    program = _program(23)
    assert " in enumerate(" in program
    assert ", 1):" in program
    assert "dc5: dict[str, int] = {x: len(x)" in program
    assert ": tuple[int, int, int]" in program


def test_seed_28_carries_zip_iteration() -> None:
    program = _program(28)
    assert " in zip(" in program
    assert "strict=True" in program


def test_seed_37_carries_reversed_iteration() -> None:
    program = _program(37)
    assert " in reversed(" in program


def test_seed_16_carries_mapping_items_and_set_comprehension() -> None:
    program = _program(16)
    assert ".items():" in program
    assert "{x % 3 for x in" in program


def test_seed_11_carries_slicing_and_builtin_tail() -> None:
    program = _program(11)
    assert "[::-1]" in program
    assert "key=len" in program
    assert "reverse=True" in program
    assert "sum(x * x for x in" in program


def test_seed_3_carries_list_comprehensions() -> None:
    program = _program(3)
    assert "lc3: list[int] = [x * 3 for x in" in program
    assert "[x + 1 for x in lc3 if x > 3]" in program


def test_seed_126_carries_method_tail_and_slice_assignment() -> None:
    program = _program(126)
    assert ".isalnum()" in program
    assert "sa3[1:3] =" in program


def test_seed_178_carries_nested_comprehension_and_bytes_methods() -> None:
    program = _program(178)
    assert "[y for x in nc1 for y in x]" in program
    assert '.replace(b"a", b"z")' in program
    assert '.rfind(b"b")' in program
    assert '.rsplit(b"b", 1)' in program


def test_seed_86_carries_splitlines_and_empty_partition() -> None:
    program = _program(86)
    assert '"a\\nb\\n".partition(",")' in program
    assert '"a\\nb\\n".rpartition(",")' in program
    assert '"a\\nb\\n".splitlines()' in program
