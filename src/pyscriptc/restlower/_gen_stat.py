"""GENERATED from lowering/stat.toml by scripts/gen_lowering.py - do not edit.

stat call lowering: the stat mode bit predicates
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_S_ISREG(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["mode"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "stat.S_ISREG expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "stat.S_ISREG argument is int")
    return lo._abi_call("stat", "S_ISREG", [arg0], {"kind": "bool"}, "ps_stat_isreg", span)


def _lower_S_ISDIR(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["mode"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "stat.S_ISDIR expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "stat.S_ISDIR argument is int")
    return lo._abi_call("stat", "S_ISDIR", [arg0], {"kind": "bool"}, "ps_stat_isdir", span)


def _lower_S_ISLNK(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["mode"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "stat.S_ISLNK expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "stat.S_ISLNK argument is int")
    return lo._abi_call("stat", "S_ISLNK", [arg0], {"kind": "bool"}, "ps_stat_islnk", span)


def _stat_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "S_ISREG":
        return _lower_S_ISREG(lo, node, span)
    elif attr == "S_ISDIR":
        return _lower_S_ISDIR(lo, node, span)
    elif attr == "S_ISLNK":
        return _lower_S_ISLNK(lo, node, span)
    lo.fail(node, "PS2001", f"stat.{attr} is not in the lowered subset of stat")
    raise AssertionError("unreachable")
