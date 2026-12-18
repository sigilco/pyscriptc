"""The compile-time constant evaluator (issue #1773, phase 1).

The algebra is verified two ways: the scalar oracle cases check the
folded answer against CPython's own semantics, and the refusal cases
check the operations that must stay runtime computations — division by
zero raises catchably at runtime, i64-escaping arithmetic follows the
machine semantics, bool arithmetic is a subset fence.
"""

from __future__ import annotations

import pyscriptc._irnode as _ir
from pyscriptc.tacc import tacc
from pyscriptc.ctfe import MISSING, evaluate
from pyscriptc.tirserde import node_to_dict


def _const(value, kind: str):
    if kind == "int":
        return node_to_dict(_ir.const_node(_ir.P_INT, str(value), _ir.t_leaf("int"), None))
    if kind == "float":
        return node_to_dict(_ir.const_node(_ir.P_FLOAT, repr(value), _ir.t_leaf("float"), None))
    if kind == "bool":
        return node_to_dict(_ir.const_node(_ir.P_BOOL, "true" if value else "false", _ir.t_leaf("bool"), None))
    if kind == "str":
        return node_to_dict(_ir.const_node(_ir.P_STR, value, _ir.t_leaf("str"), None))
    if kind == "none":
        return node_to_dict(_ir.const_node(_ir.P_NONE, "", _ir.t_leaf("none"), None))
    raise AssertionError(kind)


def _binary(op: str, left, right, typ: str):
    return node_to_dict(_ir.binary(op, dict_to_node_fn(left), dict_to_node_fn(right), _ir.t_leaf(typ), None))


def dict_to_node_fn(node):
    from pyscriptc.tirserde import dict_to_node

    return dict_to_node(node)


def _unary(op: str, operand, typ: str):
    return node_to_dict(_ir.unary(op, dict_to_node_fn(operand), _ir.t_leaf(typ), None))


def _compare(op: str, left, right):
    return node_to_dict(_ir.compare(op, dict_to_node_fn(left), dict_to_node_fn(right), _ir.t_leaf("bool"), None))


def test_const_scalars_round_trip() -> None:
    assert evaluate(_const(42, "int")) == 42
    assert evaluate(_const(-7, "int")) == -7
    assert evaluate(_const(2.5, "float")) == 2.5
    assert evaluate(_const(True, "bool")) is True
    assert evaluate(_const(False, "bool")) is False
    assert evaluate(_const("abc", "str")) == "abc"
    none_val = evaluate(_const(None, "none"))
    assert none_val is None


def test_int_arithmetic_matches_cpython() -> None:
    for left, right in [(7, 3), (-7, 3), (7, -3), (0, 5), (2**40, 3)]:
        for op in ["+", "-", "*", "//", "%"]:
            node = _binary(op, _const(left, "int"), _const(right, "int"), "int")
            assert evaluate(node) == eval(f"left {op} right"), (op, left, right)


def test_int_arithmetic_refuses_zero_division() -> None:
    for op in ["//", "%"]:
        node = _binary(op, _const(5, "int"), _const(0, "int"), "int")
        assert evaluate(node) is MISSING


def test_int_arithmetic_refuses_i64_escape() -> None:
    big = 2**62
    node = _binary("*", _const(big, "int"), _const(4, "int"), "int")
    assert evaluate(node) is MISSING
    node = _binary("+", _const(2**63 - 1, "int"), _const(1, "int"), "int")
    assert evaluate(node) is MISSING
    node = _binary("+", _const(2**62, "int"), _const(2**62, "int"), "int")
    assert evaluate(node) is MISSING


def test_int_pow_refuses_negative_and_huge_exponents() -> None:
    assert evaluate(_binary("**", _const(2, "int"), _const(-1, "int"), "int")) is MISSING
    assert evaluate(_binary("**", _const(2, "int"), _const(1000, "int"), "int")) is MISSING
    assert evaluate(_binary("**", _const(2, "int"), _const(10, "int"), "int")) == 1024


def test_bitwise_and_shift() -> None:
    assert evaluate(_binary("|", _const(6, "int"), _const(3, "int"), "int")) == 7
    assert evaluate(_binary("&", _const(6, "int"), _const(3, "int"), "int")) == 2
    assert evaluate(_binary("^", _const(6, "int"), _const(3, "int"), "int")) == 5
    assert evaluate(_binary("<<", _const(1, "int"), _const(4, "int"), "int")) == 16
    assert evaluate(_binary(">>", _const(16, "int"), _const(2, "int"), "int")) == 4
    assert evaluate(_binary("<<", _const(1, "int"), _const(-1, "int"), "int")) is MISSING


def test_float_arithmetic() -> None:
    assert evaluate(_binary("+", _const(1.5, "float"), _const(2.25, "float"), "float")) == 3.75
    assert evaluate(_binary("/", _const(7.0, "float"), _const(2.0, "float"), "float")) == 3.5
    assert evaluate(_binary("/", _const(1.0, "float"), _const(0.0, "float"), "float")) is MISSING


def test_int_division_lifts_to_float() -> None:
    assert evaluate(_binary("/", _const(7, "int"), _const(2, "int"), "float")) == 3.5
    assert evaluate(_binary("/", _const(7, "int"), _const(0, "int"), "float")) is MISSING


def test_str_concat_and_other_types() -> None:
    assert evaluate(_binary("+", _const("a", "str"), _const("b", "str"), "str")) == "ab"
    assert evaluate(_binary("+", _const(1, "int"), _const("b", "str"), "str")) is MISSING


def test_unary_ops() -> None:
    assert evaluate(_unary("-", _const(5, "int"), "int")) == -5
    assert evaluate(_unary("+", _const(5, "int"), "int")) == 5
    assert evaluate(_unary("not", _const(0, "int"), "bool")) is True
    assert evaluate(_unary("not", _const("", "str"), "bool")) is True
    assert evaluate(_unary("not", _const("x", "str"), "bool")) is False
    assert evaluate(_unary("not", _const(True, "bool"), "bool")) is False
    assert evaluate(_unary("~", _const(5, "int"), "int")) == -6


def test_comparisons() -> None:
    assert evaluate(_compare("<", _const(1, "int"), _const(2, "int"))) is True
    assert evaluate(_compare("==", _const("a", "str"), _const("a", "str"))) is True
    assert evaluate(_compare("!=", _const(1, "int"), _const(2, "int"))) is True
    assert evaluate(_compare(">=", _const(2, "int"), _const(2, "int"))) is True


def test_nested_expressions_fold_recursively() -> None:
    # (1 + 2) * 3 == 9, deep nesting inside unary and compare.
    inner = _binary("+", _const(1, "int"), _const(2, "int"), "int")
    outer = _binary("*", inner, _const(3, "int"), "int")
    assert evaluate(outer) == 9
    assert evaluate(_unary("-", outer, "int")) == -9
    assert evaluate(_compare("==", outer, _const(9, "int"))) is True


def test_unknown_shapes_answer_missing_not_wrong() -> None:
    assert evaluate({"kind": "call", "callee": {}}) is MISSING
    assert evaluate({"kind": "name", "id": "x"}) is MISSING
    assert evaluate(None) is MISSING
    assert evaluate("not even a dict") is MISSING
    unknown_op = {"kind": "binary", "op": "unknown-op", "left": _const(1, "int"), "right": _const(2, "int")}
    assert evaluate(unknown_op) is MISSING


def test_bool_operands_refuse_arithmetic() -> None:
    # bool arithmetic is a subset fence (PS2004): the algebra answers
    # MISSING rather than compute on a shape the lowering refuses.
    assert evaluate(_binary("+", _const(True, "bool"), _const(1, "int"), "int")) is MISSING


def test_evaluate_ast_matches_cpython() -> None:
    import ast as _ast

    from pyscriptc.ctfe import evaluate_ast

    cases = [
        ("1 + 2 * 3", 7),
        ("(1 + 2) * 3", 9),
        ("-5 + 3", -2),
        ("2 ** 8", 256),
        ("7 // 2", 3),
        ("7 % -2", -1),
        ("'a' + 'b'", "ab"),
        ("1 if True else 2", 1),
        ("1 if 5 < 4 else 2", 2),
        ("True and 5", 5),
        ("0 or 'x'", "x"),
        ("not 0", True),
        ("~5", -6),
        ("1.5 + 2.25", 3.75),
    ]
    for src, want in cases:
        assert evaluate_ast(_ast.parse(src, mode="eval").body) == want, src


def test_evaluate_ast_refusals() -> None:
    import ast as _ast

    from pyscriptc.ctfe import evaluate_ast

    for src in ["1 // 0", "2 ** -1", "1 << 64", "2 ** 100", "x + 1", "f(1)", "obj.attr", "[1, 2][0]"]:
        assert evaluate_ast(_ast.parse(src, mode="eval").body) is MISSING, src


def test_evaluate_ast_names_delegate_to_the_caller_scope() -> None:
    import ast as _ast

    from pyscriptc.ctfe import evaluate_ast

    def resolve(node):
        import ast as _a

        if isinstance(node, _a.Name):
            return 41 if node.id == "BASE" else MISSING
        if isinstance(node, _a.Attribute) and node.attr == "pi":
            return 3
        return MISSING

    assert evaluate_ast(_ast.parse("BASE + 1", mode="eval").body, resolve=resolve) == 42
    assert evaluate_ast(_ast.parse("OTHER + 1", mode="eval").body, resolve=resolve) is MISSING
    assert evaluate_ast(_ast.parse("mod.pi * 2", mode="eval").body, resolve=resolve) == 6


def _span():
    return {"file": "<test>", "line": 1, "col": 1, "endLine": 1, "endCol": 2}


def test_materialize_scalars_round_trip() -> None:
    from pyscriptc.ctfe import const_value, materialize

    for value in (42, -7, 0, 2**63 - 1, 1.5, -0.25, "abc", b"xy", True, False, None):
        node = materialize(value, _span())
        assert node is not MISSING, value
        assert tacc(node, "kind") == "const"
        assert const_value(node) == value, value


def test_materialize_lists_become_display_nodes() -> None:
    from pyscriptc.ctfe import const_value, materialize

    node = materialize([1, 2, 3], _span())
    assert tacc(node, "kind") == "list"
    assert [const_value(elem) for elem in tacc(node, "elems")] == [1, 2, 3]
    assert tacc(tacc(node, "type"), "kind") == "list"


def test_materialize_dicts_become_pair_nodes() -> None:
    from pyscriptc.ctfe import const_value, materialize

    node = materialize({"a": 1, "b": 2}, _span())
    assert tacc(node, "kind") == "dict"
    assert [const_value(tacc(pair, "key")) for pair in tacc(node, "pairs")] == ["a", "b"]
    assert [const_value(tacc(pair, "value")) for pair in tacc(node, "pairs")] == [1, 2]


def test_materialize_nests_containers() -> None:
    from pyscriptc.ctfe import const_value, materialize

    node = materialize({"xs": [1, 2]}, _span())
    inner = tacc(tacc(node, "pairs")[0], "value")
    assert tacc(inner, "kind") == "list"
    assert [const_value(elem) for elem in tacc(inner, "elems")] == [1, 2]


def test_materialize_refusals() -> None:
    from pyscriptc.ctfe import materialize

    # Empty containers carry no element type to spell; mixed containers are
    # not the subset's homogeneous shape; tuples and sets have no spelling
    # yet; non-Latin-1 text fences exactly like the literal path.
    assert materialize([], _span()) is MISSING
    assert materialize({}, _span()) is MISSING
    assert materialize([1, "a"], _span()) is MISSING
    assert materialize((1, 2), _span()) is MISSING
    assert materialize({1, 2}, _span()) is MISSING
    assert materialize("\u203d", _span()) is MISSING
    assert materialize([[], [1]], _span()) is MISSING
