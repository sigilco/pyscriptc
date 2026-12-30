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


def test_seed_66_carries_tuple_and_str_classification_shapes() -> None:
    _assert_seed_contains(66, ": tuple[int, int, int]", ".isalpha()", ".isdigit()", ".isalnum()", ".isspace()")


def test_seed_19_carries_set_and_object_shapes() -> None:
    _assert_seed_contains(19, ": set[str]", "= FuzzCounter(", ".bump(")


def test_seed_4_carries_generator_expression_and_stepped_slicing() -> None:
    _assert_seed_contains(4, "sum(x * x for x in", "[::-1]", "[:-1]")


def test_seed_5_carries_loop_control_slice_assignment_and_object_construction() -> None:
    _assert_seed_contains(5, "for lx", "continue", "break", "[1:3] =", "= FuzzCounter(")


def test_seed_23_carries_enumerate_iteration() -> None:
    _assert_seed_contains(23, " in enumerate(", ", 1):")


def test_seed_52_carries_zip_iteration() -> None:
    _assert_seed_contains(52, " in zip(", "strict=True")


def test_seed_15_carries_reversed_iteration() -> None:
    _assert_seed_contains(15, " in reversed(")


def test_seed_9_carries_mapping_items_iteration() -> None:
    _assert_seed_contains(9, ".items():")


def test_seed_33_carries_set_comprehension() -> None:
    _assert_seed_contains(33, "{x % 3 for x in")


def test_seed_89_carries_loop_else_and_make_consume_calls() -> None:
    _assert_seed_contains(89, 'print("done")', 'print("no-break")', "= make_values(", "total_of(")


def test_seed_46_carries_list_comprehension_filters_and_call_forms() -> None:
    _assert_seed_contains(46, "[x + 1 for x in", " if x > ", "total_with_defaults(1)", "pair_after(1)")


def test_seed_63_carries_keyed_minmax_reverse_sorting_and_parameter_mutation() -> None:
    _assert_seed_contains(63, "key=len", "reverse=True", "push_extra(")


def test_seed_93_carries_bytes_reverse_scan_methods() -> None:
    _assert_seed_contains(93, '.replace(b"a", b"z")', '.rfind(b"b")', '.rsplit(b"b", 1)')


def test_seed_37_carries_nested_comprehension_and_empty_partition() -> None:
    _assert_seed_contains(37, "[y for x in nc4 for y in x]", '"a\\nb\\n".partition(",")', '"a\\nb\\n".rpartition(",")')


def test_seed_250_carries_chained_comparison_and_conditional_expression() -> None:
    _assert_seed_contains(250, "cf5 < 3 < 4", "cf5 < 3 != 4", "10 if cf5 < 3 else 20")


def test_seed_30_carries_unpacking_subscript_augmentation_and_truthiness() -> None:
    _assert_seed_contains(30, "ua1, ub1 = 1, 2", "ue1 = uf1 = 5", "sa2[0] += 6", 'print("yes")', 'print("no")')


def test_seed_0_carries_object_data_while_else_exception_cleanup_and_call_forms() -> None:
    _assert_seed_contains(0, "od4.copy()", "while dw4 < 2", 'print("fin")', "total_with_defaults(3)", "pair_after(3)")


def test_seed_2_carries_recursive_helper_call() -> None:
    _assert_seed_contains(2, "def fact(", "print(fact(")


def test_seed_7_carries_parameter_mutation_helper_call() -> None:
    _assert_seed_contains(7, "def push_extra(", "push_extra(hv")


def test_seed_9_carries_transform_helper_call() -> None:
    _assert_seed_contains(9, "def shout(", "print(shout(")
