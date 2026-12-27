"""GENERATED from lowering/fnmatch.toml by scripts/gen_lowering.py - do not edit.

fnmatch call lowering: the shell-style pattern match
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_fnmatch(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "fnmatch.fnmatch expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "fnmatch.fnmatch argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "fnmatch.fnmatch argument is str")
    return lo._abi_call("fnmatch", "fnmatch", [arg0, arg1], {"kind": "bool"}, "ps_fnmatch", span)


def _lower_filter(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "fnmatch.filter expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "list" or tacc(tacc(tacc(arg0, "type"), "elem"), "kind") != "str":
        lo.fail(node, "PS1003", f"fnmatch.filter argument is {_show(tacc(arg0, 'type'))}, expected list[str]")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"fnmatch.filter argument is {_show(tacc(arg1, 'type'))}, expected str")
    return lo._abi_call(
        "fnmatch", "filter", [arg0, arg1], {"kind": "list", "elem": {"kind": "str"}}, "ps_fnfilter", span
    )


def _fnmatch_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "fnmatch":
        return _lower_fnmatch(lo, node, span)
    elif attr == "filter":
        return _lower_filter(lo, node, span)
    lo.fail(node, "PS2001", f"fnmatch.{attr} is not in the lowered subset of fnmatch")
    raise AssertionError("unreachable")
