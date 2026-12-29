"""GENERATED from lowering/base64.toml by scripts/gen_lowering.py - do not edit.

base64 call lowering: the fixed bytes and buffer base64 codec calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_b64encode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "base64.b64encode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "bytes":
        lo.fail(node, "PS1003", f"base64.b64encode argument is {_show(tacc(arg0, 'type'))}, expected bytes")
    return lo._abi_call("base64", "b64encode", [arg0], {"kind": "bytes"}, "", span)


def _lower_standard_b64encode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "base64.standard_b64encode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "bytes":
        lo.fail(node, "PS1003", f"base64.standard_b64encode argument is {_show(tacc(arg0, 'type'))}, expected bytes")
    return lo._abi_call("base64", "standard_b64encode", [arg0], {"kind": "bytes"}, "", span)


def _lower_urlsafe_b64encode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "base64.urlsafe_b64encode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "bytes":
        lo.fail(node, "PS1003", f"base64.urlsafe_b64encode argument is {_show(tacc(arg0, 'type'))}, expected bytes")
    return lo._abi_call("base64", "urlsafe_b64encode", [arg0], {"kind": "bytes"}, "", span)


def _lower_b64decode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "base64.b64decode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") not in {"str", "bytes"}:
        lo.fail(node, "PS1003", f"base64.b64decode argument is {_show(tacc(arg0, 'type'))}, expected str or bytes")
    return lo._abi_call("base64", "b64decode", [arg0], {"kind": "bytes"}, "", span)


def _lower_standard_b64decode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "base64.standard_b64decode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") not in {"str", "bytes"}:
        lo.fail(
            node, "PS1003", f"base64.standard_b64decode argument is {_show(tacc(arg0, 'type'))}, expected str or bytes"
        )
    return lo._abi_call("base64", "standard_b64decode", [arg0], {"kind": "bytes"}, "", span)


def _lower_urlsafe_b64decode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "base64.urlsafe_b64decode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") not in {"str", "bytes"}:
        lo.fail(
            node, "PS1003", f"base64.urlsafe_b64decode argument is {_show(tacc(arg0, 'type'))}, expected str or bytes"
        )
    return lo._abi_call("base64", "urlsafe_b64decode", [arg0], {"kind": "bytes"}, "", span)


def _base64_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "b64encode":
        return _lower_b64encode(lo, node, span)
    elif attr == "standard_b64encode":
        return _lower_standard_b64encode(lo, node, span)
    elif attr == "urlsafe_b64encode":
        return _lower_urlsafe_b64encode(lo, node, span)
    elif attr == "b64decode":
        return _lower_b64decode(lo, node, span)
    elif attr == "standard_b64decode":
        return _lower_standard_b64decode(lo, node, span)
    elif attr == "urlsafe_b64decode":
        return _lower_urlsafe_b64decode(lo, node, span)
    lo.fail(node, "PS2001", f"base64.{attr} is not in the lowered subset of base64")
    raise AssertionError("unreachable")
