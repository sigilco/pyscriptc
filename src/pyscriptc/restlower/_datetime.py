"""datetime constructor lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _class, _const_int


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
