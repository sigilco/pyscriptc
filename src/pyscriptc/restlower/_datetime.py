"""datetime constructor lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _binary, _cast_float, _class, _const_int
from pyscriptc.tacc import tacc, tget, tset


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
            tset(param, "default", _const_int(0, span))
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
        typ = tget(arg, "type") or {}
        if tget(typ, "kind") != "class" or tget(typ, "name") != "TimeZone":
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
    typ = tget(arg, "type") or {}
    if tget(typ, "kind") != "class" or tget(typ, "name") != "TimeDelta":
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
        if tacc(extra, "kind") == "const" and tget(extra, "value") == 0:
            return base
        scaled = _binary("*", extra, _const_int(factor, span), {"kind": "int"}, span)
        if tacc(base, "kind") == "const" and tget(base, "value") == 0:
            return scaled
        return _binary("+", base, scaled, {"kind": "int"}, span)

    days = fold(days, weeks, 7)
    seconds = fold(fold(seconds, minutes, 60), hours, 3600)
    micros = fold(micros, millis, 1000)
    return lo._abi_call("datetime", "timedelta", [days, seconds, micros], _class("TimeDelta"), "ps_delta_new", span)


def _datetime_ctor(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`datetime(...)` with the optional tzinfo (issue #1819 tail).

    The base seven fields lower exactly like the generic row; the eighth
    is the awareness: absent or None is the naive construction it always
    was, a timezone object composes the naive constructor with the
    replace-tz ABI row (every field -1, the exact mechanism
    `dt.replace(tzinfo=tz)` already lowers to). The tz slot leaves the
    shared fill because neither the none default nor the timezone value
    is the other's type; positional or keyword, CPython's eighth slot
    rides the same path.
    """

    tz_node: ast.expr | None = None
    rest_keywords = []
    for keyword in node.keywords:
        if keyword.arg == "tzinfo":
            tz_node = keyword.value
        else:
            rest_keywords.append(keyword)
    rest_args = list(node.args)
    if tz_node is None and len(rest_args) == 8:
        tz_node = rest_args.pop()
    if len(rest_args) > 8:
        lo.fail(node, "PS2003", "datetime.datetime expects at most 8 argument(s)")
    base_node = ast.copy_location(
        ast.Call(func=node.func, args=rest_args, keywords=rest_keywords),
        node,
    )
    ast.fix_missing_locations(base_node)

    names = ["year", "month", "day", "hour", "minute", "second", "microsecond"]
    params: list[dict[str, Any]] = []
    for index, name in enumerate(names):
        param: dict[str, Any] = {"name": name, "type": {"kind": "int"}}
        if index >= 3:
            tset(param, "default", _const_int(0, span))
        params.append(param)
    base_args = lo._fill_args(base_node, params, "datetime.datetime")
    base = lo._abi_call("datetime", "datetime", base_args, _class("DateTime"), "ps_dt_new", span)
    if tz_node is None or (isinstance(tz_node, ast.Constant) and tz_node.value is None):
        return base
    tz = lo._expr(tz_node)
    if tget(tacc(tz, "type"), "kind") != "class" or tget(tacc(tz, "type"), "name") != "TimeZone":
        lo.fail(node, "PS1003", "datetime tzinfo is a timezone or None")
    replace_args = [base] + [_const_int(-1, span) for _ in range(7)] + [tz]
    return lo._abi_call("datetime", "datetime.replace", replace_args, _class("DateTime"), "ps_dt_replace_tz", span)


def _fromtimestamp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`datetime.fromtimestamp(ts)` and `fromtimestamp(ts, tz)` (issue #1819 tail).

    The bare form is the naive local wall reading it always was. The tz
    form renders the same instant in the fixed offset's wall clock - the
    gm split of the stamp shifted by the offset, the microsecond rounding
    exactly the naive fill's - and stamps the offset on the record. CPython
    takes the tz positionally or by keyword; both spellings ride one path.
    """

    tz_node: ast.expr | None = None
    rest_args = list(node.args)
    for keyword in node.keywords:
        if keyword.arg == "tz":
            tz_node = keyword.value
        else:
            lo.fail(node, "PS2003", "datetime.datetime.fromtimestamp takes only the tz keyword")
    if tz_node is None and len(rest_args) == 2:
        tz_node = rest_args.pop()
    if len(rest_args) != 1:
        lo.fail(node, "PS2003", "datetime.datetime.fromtimestamp expects 1 or 2 argument(s)")
    ts = lo._expr(rest_args[0])
    if tget(tacc(ts, "type"), "kind") == "int":
        # CPython takes any int where the stamp is a float: the C row reads
        # a double, so the i64 spelling must widen or the timestamp is
        # register garbage (issue #2449).
        ts = _cast_float(ts, span)
    if tz_node is None or (isinstance(tz_node, ast.Constant) and tz_node.value is None):
        return lo._abi_call("datetime", "datetime.fromtimestamp", [ts], _class("DateTime"), "ps_dt_fromtimestamp", span)
    tz = lo._expr(tz_node)
    if tget(tacc(tz, "type"), "kind") != "class" or tget(tacc(tz, "type"), "name") != "TimeZone":
        lo.fail(node, "PS1003", "datetime.fromtimestamp tz is a timezone")
    return lo._abi_call(
        "datetime", "datetime.fromtimestamp", [ts, tz], _class("DateTime"), "ps_dt_fromtimestamp_tz", span
    )
