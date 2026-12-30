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


def test_seed_34_carries_tuple_iteration_and_set_comprehension() -> None:
    _assert_seed_contains(34, ": tuple[int, int, int]", "{x % 3 for x in")


def test_seed_134_carries_str_classification_methods() -> None:
    _assert_seed_contains(134, ".isalpha()", ".isdigit()", ".isalnum()", ".isspace()")


def test_seed_253_carries_set_and_object_shapes() -> None:
    _assert_seed_contains(253, ": set[str]", "= FuzzCounter(", ".bump(")


def test_seed_4_carries_generator_expression_and_stepped_slicing() -> None:
    _assert_seed_contains(4, "sum(x * x for x in", "[::-1]", "[:-1]")


def test_seed_313_carries_loop_control_slice_assignment_and_object_construction() -> None:
    _assert_seed_contains(313, "for lx1", "continue", "break", "[1:3] =", "= FuzzCounter(")


def test_seed_23_carries_enumerate_iteration() -> None:
    _assert_seed_contains(23, " in enumerate(", ", 1):")


def test_seed_5_carries_zip_iteration() -> None:
    _assert_seed_contains(5, " in zip(", "strict=True")


def test_seed_14_carries_reversed_iteration() -> None:
    _assert_seed_contains(14, " in reversed(")


def test_seed_9_carries_mapping_items_iteration() -> None:
    _assert_seed_contains(9, ".items():")


def test_seed_2_carries_set_comprehension() -> None:
    _assert_seed_contains(2, "{x % 3 for x in")


def test_seed_1_carries_make_consume_and_nested_container_mutation() -> None:
    _assert_seed_contains(1, "= make_values(", "total_of(", "list[list[int]]", "dict[str, list[int]]")


def test_seed_5_carries_default_keyword_and_tuple_return_calls() -> None:
    _assert_seed_contains(5, "total_with_defaults(1)", "pair_after(1)")


def test_seed_290_carries_keyed_minmax_and_reverse_sorting() -> None:
    _assert_seed_contains(290, "key=len", "reverse=True")


def test_seed_27_carries_bytes_reverse_scan_methods() -> None:
    _assert_seed_contains(27, '.replace(b"a", b"z")', '.rfind(b"b")', '.rsplit(b"b", 1)')


def test_seed_117_carries_nested_comprehension() -> None:
    _assert_seed_contains(117, "[y for x in nc5 for y in x]")


def test_seed_21_carries_empty_partition_shapes() -> None:
    _assert_seed_contains(21, '"a\\nb\\n".partition(",")', '"a\\nb\\n".rpartition(",")')


def test_seed_286_carries_chained_comparison_and_conditional_expression() -> None:
    _assert_seed_contains(286, "cf1 < 2 < 3", "cf1 < 2 != 3", "10 if cf1 < 2 else 20")


def test_seed_41_carries_unpacking_and_multiple_assignment() -> None:
    _assert_seed_contains(41, "ua4, ub4 = 4, 5", "ue4 = uf4 = 8")


def test_seed_266_carries_subscript_augmentation_and_truthiness() -> None:
    _assert_seed_contains(266, "sa3[0] += 3", 'print("yes")', 'print("no")')


def test_seed_92_carries_object_data_and_while_else() -> None:
    _assert_seed_contains(92, "od4.copy()", "while dw4 < 2", 'print("done")')


def test_seed_237_carries_loop_else_and_break_else_shapes() -> None:
    _assert_seed_contains(237, 'print("done")', 'print("no-break")')


def test_seed_6_carries_recursive_helper_call() -> None:
    _assert_seed_contains(6, "def fact(", "print(fact(")


def test_seed_7_carries_parameter_mutation_helper_call() -> None:
    _assert_seed_contains(7, "def push_extra(", "push_extra(hv")


def test_seed_9_carries_transform_helper_call() -> None:
    _assert_seed_contains(9, "def shout(", "print(shout(")


def test_seed_0_carries_closure_and_nonlocal_helpers() -> None:
    _assert_seed_contains(0, "def make_adder(", "nonlocal total", "bump_counter()", "= make_adder(")


def test_seed_20_carries_generator_helper_iteration() -> None:
    _assert_seed_contains(20, "def even_gen(", "yield i * 2", "for gx2 in even_gen(")


def test_seed_2_carries_module_class_dispatch_helpers() -> None:
    _assert_seed_contains(2, "class FuzzBase", "class FuzzChild", "@property", "@classmethod", "FuzzStatic.make(")


def test_seed_19_carries_nested_caught_exception_shapes() -> None:
    _assert_seed_contains(19, 'print("outer", type(e).__name__)', 'print("inner-else")')


def test_seed_16_carries_hex_conversion() -> None:
    _assert_seed_contains(16, "hex((10 + 100))")


def test_seed_118_carries_oct_conversion() -> None:
    _assert_seed_contains(118, "oct(0)")


def test_seed_9_carries_bin_conversion() -> None:
    _assert_seed_contains(9, "bin((0 - 3))")


def test_seed_99_carries_str_conversion_and_bit_count() -> None:
    _assert_seed_contains(99, "str((5 * 7))", ".bit_count()")


def test_seed_95_carries_modular_pow() -> None:
    _assert_seed_contains(95, "pow(2, 2, 7)")


def test_seed_10_carries_bit_length() -> None:
    _assert_seed_contains(10, "(100).bit_length()")


def test_seed_63_carries_to_bytes_hex_conversion() -> None:
    _assert_seed_contains(63, '(65).to_bytes(1, "big").hex()')


def test_seed_17_carries_int_from_bytes() -> None:
    _assert_seed_contains(17, 'int.from_bytes(bytes([1, 0]), "little")')


def test_seed_5_carries_float_arithmetic() -> None:
    _assert_seed_contains(5, "fa5: float = -1.25", "fa5 + fb5", "fa5 // 1.0", "fa5 % 1.0")


def test_seed_0_carries_float_conversion_and_rounding() -> None:
    _assert_seed_contains(0, "int(fa7)", "round(fa7, 1)", "fa7.is_integer()")


def test_seed_3_carries_mixed_float_arithmetic() -> None:
    _assert_seed_contains(3, "fa6 + 3", "pow(1.5, 2)", "divmod(fa6, 0.5)")


def test_seed_8_carries_float_containers() -> None:
    _assert_seed_contains(8, "fl4: list[float]", "sorted(fl4)", "fd4: dict[str, float]", 'fd4.get("zz", 2.5)')
