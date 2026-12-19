"""GENERATED from lowering/calendar.toml by scripts/gen_lowering.py - do not edit.

calendar call lowering: the Gregorian calendar helpers
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_isleap(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["year"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "calendar.isleap expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "calendar.isleap argument is int")
    return lo._abi_call("calendar", "isleap", [arg0], {"kind": "bool"}, "ps_calendar_isleap", span)


def _lower_leapdays(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "calendar.leapdays expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "calendar.leapdays argument is int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "calendar.leapdays argument is int")
    return lo._abi_call("calendar", "leapdays", [arg0, arg1], {"kind": "int"}, "ps_calendar_leapdays", span)


def _lower_weekday(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 3:
        lo.fail(node, "PS2003", "calendar.weekday expects 3 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "calendar.weekday argument is int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "calendar.weekday argument is int")
    arg2 = lo._expr(node.args[2])
    if tacc(tacc(arg2, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "calendar.weekday argument is int")
    return lo._abi_call("calendar", "weekday", [arg0, arg1, arg2], {"kind": "int"}, "ps_calendar_weekday", span)


def _calendar_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "isleap":
        return _lower_isleap(lo, node, span)
    elif attr == "leapdays":
        return _lower_leapdays(lo, node, span)
    elif attr == "weekday":
        return _lower_weekday(lo, node, span)
    lo.fail(node, "PS2001", f"calendar.{attr} is not in the lowered subset of calendar")
    raise AssertionError("unreachable")
