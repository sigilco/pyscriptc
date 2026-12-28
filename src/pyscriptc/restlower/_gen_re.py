"""GENERATED from lowering/re.toml by scripts/gen_lowering.py - do not edit.

re call lowering: the escape, substitution and split calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_escape(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "re.escape expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"re.escape argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("re", "escape", [arg0], {"kind": "str"}, "", span)


def _lower_sub(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "pattern", "type": {"kind": "str"}},
        {"name": "repl", "type": {"kind": "str"}},
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "count",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
        {
            "name": "flags",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "re.sub")
    return lo._abi_call("re", "sub", args, {"kind": "str"}, "", span)


def _lower_split(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "pattern", "type": {"kind": "str"}},
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "maxsplit",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
        {
            "name": "flags",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "re.split")
    return lo._abi_call("re", "split", args, {"kind": "list", "elem": {"kind": "str"}}, "", span)


def _re_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "escape":
        return _lower_escape(lo, node, span)
    elif attr == "sub":
        return _lower_sub(lo, node, span)
    elif attr == "split":
        return _lower_split(lo, node, span)
    lo.fail(node, "PS2001", f"re.{attr} is not in the lowered subset of re")
    raise AssertionError("unreachable")
