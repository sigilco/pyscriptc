"""GENERATED from lowering/datetime.toml by scripts/gen_lowering.py - do not edit.

datetime call lowering: the date and time records and their constructors
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.ir import types_equal
from pyscriptc.lower._core import _show
from pyscriptc.restlower._shared import _cast_float
from pyscriptc.tacc import tacc


def _lower_date_fromisoformat(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "datetime.date.fromisoformat expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"datetime.date.fromisoformat argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call(
        "datetime", "date.fromisoformat", [arg0], {"kind": "class", "name": "Date"}, "ps_date_fromiso", span
    )


def _lower_date_fromordinal(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "datetime.date.fromordinal expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"datetime.date.fromordinal argument is {_show(tacc(arg0, 'type'))}, expected int")
    return lo._abi_call(
        "datetime", "date.fromordinal", [arg0], {"kind": "class", "name": "Date"}, "ps_date_fromord", span
    )


def _lower_date_fromtimestamp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "datetime.date.fromtimestamp expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"datetime.date.fromtimestamp argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call(
        "datetime", "date.fromtimestamp", [arg0], {"kind": "class", "name": "Date"}, "ps_date_fromtimestamp", span
    )


def _lower_datetime_combine(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "datetime.datetime.combine expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if not types_equal(tacc(arg0, "type"), {"kind": "class", "name": "Date"}):
        lo.fail(node, "PS1003", f"datetime.datetime.combine argument is {_show(tacc(arg0, 'type'))}, expected Date")
    arg1 = lo._expr(node.args[1])
    if not types_equal(tacc(arg1, "type"), {"kind": "class", "name": "Time"}):
        lo.fail(node, "PS1003", f"datetime.datetime.combine argument is {_show(tacc(arg1, 'type'))}, expected Time")
    return lo._abi_call(
        "datetime", "datetime.combine", [arg0, arg1], {"kind": "class", "name": "DateTime"}, "ps_dt_combine", span
    )


def _lower_date_today(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "datetime.date.today expects 0 argument(s)")
    return lo._abi_call("datetime", "date.today", [], {"kind": "class", "name": "Date"}, "ps_date_today", span)


def _lower_datetime_fromisoformat(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "datetime.datetime.fromisoformat expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(
            node, "PS1003", f"datetime.datetime.fromisoformat argument is {_show(tacc(arg0, 'type'))}, expected str"
        )
    return lo._abi_call(
        "datetime", "datetime.fromisoformat", [arg0], {"kind": "class", "name": "DateTime"}, "ps_dt_fromiso", span
    )


def _lower_datetime_strptime(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "datetime.datetime.strptime expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"datetime.datetime.strptime argument is {_show(tacc(arg0, 'type'))}, expected str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"datetime.datetime.strptime argument is {_show(tacc(arg1, 'type'))}, expected str")
    return lo._abi_call(
        "datetime",
        "datetime.strptime",
        [arg0, arg1],
        {"kind": "class", "name": "DateTime"},
        "ps_dt_strptime_entry",
        span,
    )


def _lower_datetime_utcnow(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "datetime.datetime.utcnow expects 0 argument(s)")
    return lo._abi_call("datetime", "datetime.utcnow", [], {"kind": "class", "name": "DateTime"}, "ps_dt_utcnow", span)


def _datetime_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "date.fromisoformat":
        return _lower_date_fromisoformat(lo, node, span)
    elif attr == "date.fromordinal":
        return _lower_date_fromordinal(lo, node, span)
    elif attr == "date.fromtimestamp":
        return _lower_date_fromtimestamp(lo, node, span)
    elif attr == "datetime.combine":
        return _lower_datetime_combine(lo, node, span)
    elif attr == "date.today":
        return _lower_date_today(lo, node, span)
    elif attr == "datetime.fromisoformat":
        return _lower_datetime_fromisoformat(lo, node, span)
    elif attr == "datetime.strptime":
        return _lower_datetime_strptime(lo, node, span)
    elif attr == "datetime.utcnow":
        return _lower_datetime_utcnow(lo, node, span)
    lo.fail(node, "PS2001", f"datetime.{attr} is not in the lowered subset of datetime")
    raise AssertionError("unreachable")
