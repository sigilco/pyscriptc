# SPDX-License-Identifier: Apache-2.0
"""Generator pins for the differential fuzz grammar."""

import ast

from scripts.differential_fuzz import generate_program


def _program(seed: int) -> str:
    program = generate_program(seed)
    ast.parse(program)
    return program


def _assert_seed_contains(seed: int, *needles: str) -> None:
    program = _program(seed)
    for needle in needles:
        assert needle in program


def test_seed_68_carries_tuple_set_and_generator_expression_shapes() -> None:
    _assert_seed_contains(68, ": tuple[int, int, int]", ": set[str]", "sum(x * x for x in")


def test_seed_0_carries_for_loop_control() -> None:
    _assert_seed_contains(0, "for lx", "continue", "break")


def test_seed_23_carries_enumerate_iteration() -> None:
    _assert_seed_contains(23, " in enumerate(", ", 1):")


def test_seed_40_carries_zip_iteration() -> None:
    _assert_seed_contains(40, " in zip(", "strict=True")


def test_seed_15_carries_reversed_iteration() -> None:
    _assert_seed_contains(15, " in reversed(")


def test_seed_16_carries_mapping_items_set_comprehension_and_loop_else() -> None:
    _assert_seed_contains(16, ".items():", "{x % 3 for x in", 'print("done")', 'print("no-break")')


def test_seed_8_carries_negative_and_stepped_slicing() -> None:
    _assert_seed_contains(8, "[::-1]", "[:-1]")


def test_seed_46_carries_list_comprehension_filters() -> None:
    _assert_seed_contains(46, "[x + 1 for x in", " if x > ")


def test_seed_183_carries_keyed_minmax_and_reverse_sorting() -> None:
    _assert_seed_contains(183, "key=len", "reverse=True")


def test_seed_5_carries_slice_assignment() -> None:
    _assert_seed_contains(5, "[1:3] =")


def test_seed_88_carries_str_classification_methods() -> None:
    _assert_seed_contains(88, ".isalpha()", ".isdigit()", ".isalnum()", ".isspace()")


def test_seed_93_carries_bytes_reverse_scan_methods() -> None:
    _assert_seed_contains(93, '.replace(b"a", b"z")', '.rfind(b"b")', '.rsplit(b"b", 1)')


def test_seed_178_carries_nested_comprehension() -> None:
    _assert_seed_contains(178, "[y for x in nc1 for y in x]")


def test_seed_272_carries_splitlines_and_empty_partition() -> None:
    _assert_seed_contains(272, '"a\\nb\\n".partition(",")', '"a\\nb\\n".rpartition(",")', '"a\\nb\\n".splitlines()')


def test_seed_33_carries_chained_comparison_conditional_and_unpacking() -> None:
    _assert_seed_contains(
        33,
        "cf5 < 3 < 4",
        "cf5 < 3 != 4",
        "10 if cf5 < 3 else 20",
        "ua4, ub4 = 3, 4",
        "ue4 = uf4 = 7",
    )


def test_seed_61_carries_combined_exception_cleanup() -> None:
    _assert_seed_contains(61, "except ValueError as e:", 'print("else")', 'print("fin")')


def test_seed_13_carries_subscript_augmented_assignment_and_truthiness() -> None:
    _assert_seed_contains(13, "[0] +=", 'print("yes")', 'print("no")')
