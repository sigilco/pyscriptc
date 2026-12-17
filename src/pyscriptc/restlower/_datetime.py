"""datetime constructor lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _binary, _class, _const_int


def _ints(
    lo: Any,
    node: ast.Call,
    span: dict[str, Any],
    module: str,
    attr: str,
    symbol: str,
    cls: str,
    minimum: int,
    names: list[str],
) -> dict[str, Any]:
    params: list[dict[str, Any]] = []
    for index, name in enumerate(names):
        param: dict[str, Any] = {"name": name, "type": {"kind": "int"}}
        if index >= minimum:
            param["default"] = _const_int(0, span)
        params.append(param)
    args = lo._fill_args(node, params, f"{module}.{attr}")
    return lo._abi_call(module, attr, args, _class(cls), symbol, span)


def _now(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`datetime.datetime.now()` and `now(tz)` (issue #1819).

    The bare form is the naive local datetime it always was. The tz form
    reads the fixed offset out of the timezone object into the datetime's
    tzoff field: aware construction, no clock difference.
    """
    lo._reject_keywords(node)
    if len(node.args) == 0:
        return lo._abi_call("datetime", "datetime.now", [], _class("DateTime"), "ps_dt_now", span)
    if len(node.args) == 1:
        arg = lo._expr(node.args[0])
        typ = arg.get("type") or {}
        if typ.get("kind") != "class" or typ.get("name") != "TimeZone":
            lo.fail(node, "PS1003", "datetime.datetime.now takes a timezone argument")
        return lo._abi_call("datetime", "datetime.now", [arg], _class("DateTime"), "ps_dt_now_tz", span)
    lo.fail(node, "PS2003", "datetime.datetime.now expects 0 or 1 argument(s)")
    raise AssertionError("unreachable")


def _timezone_ctor(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`datetime.timezone(timedelta)` - the fixed-offset constructor.

    The offset must sit strictly inside +-24 hours, like CPython; the object
    carries the offset in minutes and every aware consumer reads that.
    """
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "datetime.timezone expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    typ = arg.get("type") or {}
    if typ.get("kind") != "class" or typ.get("name") != "TimeDelta":
        lo.fail(node, "PS1003", "datetime.timezone takes a timedelta")
    return lo._abi_call("datetime", "timezone", [arg], _class("TimeZone"), "ps_tz_new", span)


def _timedelta(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`timedelta` with the full CPython constructor surface.

    The runtime constructor takes the base three units; the larger ones
    fold in exactly CPython's own normalization: weeks * 7 into days,
    hours * 3600 and minutes * 60 into seconds, milliseconds * 1000 into
    microseconds. The arithmetic is exact for the int units the subset
    takes; a float unit fences on the parameter type as before.
    """

    names = ["days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks"]
    params = [{"name": name, "type": {"kind": "int"}, "default": _const_int(0, span)} for name in names]
    days, seconds, micros, millis, minutes, hours, weeks = lo._fill_args(node, params, "datetime.timedelta")

    def fold(base: dict[str, Any], extra: dict[str, Any], factor: int) -> dict[str, Any]:
        if extra["kind"] == "const" and extra.get("value") == 0:
            return base
        scaled = _binary("*", extra, _const_int(factor, span), {"kind": "int"}, span)
        if base["kind"] == "const" and base.get("value") == 0:
            return scaled
        return _binary("+", base, scaled, {"kind": "int"}, span)

    days = fold(days, weeks, 7)
    seconds = fold(fold(seconds, minutes, 60), hours, 3600)
    micros = fold(micros, millis, 1000)
    return lo._abi_call("datetime", "timedelta", [days, seconds, micros], _class("TimeDelta"), "ps_delta_new", span)
