"""operator, bisect and posixpath call lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import (
    _BIN,
    _CMP,
    _binary,
    _node_id,
    _node_type,
    _node_type_kind,
    _pin,
    _t_leaf,
    _t_list,
    _type_kind,
)
from pyscriptc.tacc import tacc


def _bisect(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", f"bisect.{attr} expects 2 argument(s)")
    seq = lo._expr(node.args[0])
    key = lo._expr(node.args[1])
    if _node_type_kind(seq) != "list" or _type_kind(tacc(_node_type(seq), "elem")) != "int":
        lo.fail(node, "PS1003", f"bisect.{attr} takes a list[int]")
    if _node_type_kind(key) != "int":
        lo.fail(node, "PS1003", f"bisect.{attr} key is int")
    symbol = "ps_bisect_left" if attr == "bisect_left" else "ps_bisect_right"
    return lo._abi_call("bisect", attr, [seq, key], _t_leaf("int"), symbol, span)


def _join(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if not 1 <= len(node.args) <= 8:
        lo.fail(node, "PS2003", "posixpath.join expects 1 to 8 argument(s)")
    args = []
    for arg_node in node.args:
        arg = lo._expr(arg_node)
        if _node_type_kind(arg) != "str":
            lo.fail(node, "PS1003", "posixpath.join arguments are str")
        args.append(arg)
    return lo._abi_call("posixpath", "join", args, _t_leaf("str"), "ps_path_join", span)


def _operator(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "truth":
        if len(node.args) != 1:
            lo.fail(node, "PS2003", "operator.truth expects 1 argument(s)")
        fake = ast.Call(func=ast.Name(id="bool", ctx=ast.Load()), args=[node.args[0]], keywords=[])
        ast.copy_location(fake, node)
        return lo._bool_call(fake, span)
    if attr in {"neg", "not_"}:
        if len(node.args) != 1:
            lo.fail(node, "PS2003", f"operator.{attr} expects 1 argument(s)")
        fake = ast.UnaryOp(op=ast.USub() if attr == "neg" else ast.Not(), operand=node.args[0])
        ast.copy_location(fake, node)
        return lo._unary(fake, span)
    if attr in {"is_", "is_not"}:
        if len(node.args) != 2:
            lo.fail(node, "PS2003", f"operator.{attr} expects 2 argument(s)")
        fake = ast.Compare(
            left=node.args[0], ops=[ast.Is() if attr == "is_" else ast.IsNot()], comparators=[node.args[1]]
        )
        ast.copy_location(fake, node)
        return lo._compare(fake, span)
    if attr == "contains":
        if len(node.args) != 2:
            lo.fail(node, "PS2003", "operator.contains expects 2 argument(s)")
        seq_node = node.args[0]
        seq_expect = None
        if isinstance(seq_node, ast.List) and not seq_node.elts:
            needle_hint = lo._infer_type_of(node.args[1])
            if needle_hint is None:
                lo.fail(node, "PS1001", "operator.contains with an empty list needs a typed item")
            seq_expect = _t_list(needle_hint)
        # Evaluate the function arguments left-to-right before spelling the
        # membership test: `item in seq` otherwise reverses side effects.
        seq = _pin(lo, lo._expr(seq_node, seq_expect), span, "ocs")
        needle = _pin(lo, lo._expr(node.args[1]), span, "ocn")
        left = ast.Name(id=_node_id(needle), ctx=ast.Load())
        right = ast.Name(id=_node_id(seq), ctx=ast.Load())
        fake = ast.Compare(left=left, ops=[ast.In()], comparators=[right])
        ast.copy_location(fake, node)
        ast.fix_missing_locations(fake)
        return lo._compare(fake, span)
    if attr in _CMP:
        if len(node.args) != 2:
            lo.fail(node, "PS2003", f"operator.{attr} expects 2 argument(s)")
        fake = ast.Compare(left=node.args[0], ops=[_CMP[attr]()], comparators=[node.args[1]])
        ast.copy_location(fake, node)
        return lo._compare(fake, span)
    if attr in _BIN:
        if len(node.args) != 2:
            lo.fail(node, "PS2003", f"operator.{attr} expects 2 argument(s)")
        fake = ast.BinOp(left=node.args[0], op=_BIN[attr](), right=node.args[1])
        ast.copy_location(fake, node)
        return lo._binary(fake, span)
    if attr == "concat":
        if len(node.args) != 2:
            lo.fail(node, "PS2003", "operator.concat expects 2 argument(s)")
        left = lo._expr(node.args[0])
        right = lo._expr(node.args[1])
        left_kind = _node_type_kind(left)
        if left_kind == _node_type_kind(right) and left_kind in {"str", "bytes"}:
            return _binary("+", left, right, _node_type(left), span)
        lo.fail(node, "PS2004", "operator.concat takes str or bytes")
    lo.fail(node, "PS2001", f"operator.{attr} is not in the lowered subset of operator")
    raise AssertionError("unreachable")
