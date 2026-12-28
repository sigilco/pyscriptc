"""GENERATED from lowering/urllib_parse.toml by scripts/gen_lowering.py - do not edit.

urllib.parse call lowering: the quoting, unquoting and URL-splitting calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.ir import types_equal
from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_quote(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "safe",
            "type": {"kind": "str"},
            "default": {"kind": "const", "value": "/", "type": {"kind": "str"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "urllib.parse.quote")
    return lo._abi_call("urllib.parse", "quote", args, {"kind": "str"}, "", span)


def _lower_quote_plus(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "safe",
            "type": {"kind": "str"},
            "default": {"kind": "const", "value": "", "type": {"kind": "str"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "urllib.parse.quote_plus")
    return lo._abi_call("urllib.parse", "quote_plus", args, {"kind": "str"}, "", span)


def _lower_urlencode(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "urllib.parse.urlencode expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if not types_equal(tacc(arg0, "type"), {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "str"}}):
        lo.fail(
            node, "PS1003", f"urllib.parse.urlencode argument is {_show(tacc(arg0, 'type'))}, expected dict[str, str]"
        )
    return lo._abi_call("urllib.parse", "urlencode", [arg0], {"kind": "str"}, "", span)


def _lower_parse_qs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "urllib.parse.parse_qs expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"urllib.parse.parse_qs argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call(
        "urllib.parse",
        "parse_qs",
        [arg0],
        {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "list", "elem": {"kind": "str"}}},
        "",
        span,
    )


def _lower_unquote(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "urllib.parse.unquote expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"urllib.parse.unquote argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("urllib.parse", "unquote", [arg0], {"kind": "str"}, "", span)


def _lower_unquote_plus(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "urllib.parse.unquote_plus expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"urllib.parse.unquote_plus argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("urllib.parse", "unquote_plus", [arg0], {"kind": "str"}, "", span)


def _lower_urlsplit(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "urllib.parse.urlsplit expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"urllib.parse.urlsplit argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("urllib.parse", "urlsplit", [arg0], {"kind": "class", "name": "SplitResult"}, "", span)


def _lower_urlparse(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "urllib.parse.urlparse expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"urllib.parse.urlparse argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("urllib.parse", "urlparse", [arg0], {"kind": "class", "name": "ParseResult"}, "", span)


def _urllib_parse_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "quote":
        return _lower_quote(lo, node, span)
    elif attr == "quote_plus":
        return _lower_quote_plus(lo, node, span)
    elif attr == "urlencode":
        return _lower_urlencode(lo, node, span)
    elif attr == "parse_qs":
        return _lower_parse_qs(lo, node, span)
    elif attr == "unquote":
        return _lower_unquote(lo, node, span)
    elif attr == "unquote_plus":
        return _lower_unquote_plus(lo, node, span)
    elif attr == "urlsplit":
        return _lower_urlsplit(lo, node, span)
    elif attr == "urlparse":
        return _lower_urlparse(lo, node, span)
    lo.fail(node, "PS2001", f"urllib.parse.{attr} is not in the lowered subset of urllib.parse")
    raise AssertionError("unreachable")
