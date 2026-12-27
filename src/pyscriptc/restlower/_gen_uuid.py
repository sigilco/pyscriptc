"""GENERATED from lowering/uuid.toml by scripts/gen_lowering.py - do not edit.

uuid call lowering: random, time-based and name-based UUID canonical text
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_uuid1(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "uuid.uuid1 expects 0 argument(s)")
    return lo._abi_call("uuid", "uuid1", [], {"kind": "str"}, "ps_uuid1", span)


def _lower_uuid4(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "uuid.uuid4 expects 0 argument(s)")
    return lo._abi_call("uuid", "uuid4", [], {"kind": "str"}, "ps_uuid4", span)


def _lower_uuid5(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "uuid.uuid5 expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "uuid.uuid5 argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "uuid.uuid5 argument is str")
    return lo._abi_call("uuid", "uuid5", [arg0, arg1], {"kind": "str"}, "ps_uuid5", span)


def _lower_UUID(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "uuid.UUID expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "uuid.UUID argument is str")
    return lo._abi_call("uuid", "UUID", [arg0], {"kind": "str"}, "ps_uuid_parse", span)


def _uuid_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "uuid1":
        return _lower_uuid1(lo, node, span)
    elif attr == "uuid4":
        return _lower_uuid4(lo, node, span)
    elif attr == "uuid5":
        return _lower_uuid5(lo, node, span)
    elif attr == "UUID":
        return _lower_UUID(lo, node, span)
    lo.fail(node, "PS2001", f"uuid.{attr} is not in the lowered subset of uuid")
    raise AssertionError("unreachable")
