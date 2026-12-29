"""GENERATED from lowering/re.toml by scripts/gen_lowering.py - do not edit.

re call lowering: the escape, compile, substitution, split and optional-match calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.lower._calls_more import _t_class, _t_leaf
from pyscriptc.lower._core import _const_bool as _ir_const_bool
from pyscriptc.lower._core import _mk_span, _name, _show
from pyscriptc.tacc import tacc
from pyscriptc.tirserde import dict_to_node


def _lower_escape(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "re.escape expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"re.escape argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("re", "escape", [arg0], {"kind": "str"}, "", span)


def _lower_compile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "pattern", "type": {"kind": "str"}},
        {
            "name": "flags",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "re.compile")
    return lo._abi_call("re", "compile", args, {"kind": "class", "name": "Pattern"}, "", span)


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


def _lower_search(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "pattern", "type": {"kind": "str"}},
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "flags",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "re.search")
    opt_t = lo._opt_type(_t_class("Match"), node)
    res = lo._opt_box(None, opt_t, span)
    dest = tacc(res, "id")
    hit = lo._abi_call("re", "search.hit", args, _t_leaf("bool"), "ps_re_search_hit", span)
    made = lo._abi_call("re", "search.make", args, tacc(opt_t, "elem"), "ps_re_search_make", span)
    tag = _ir.setattr_stmt(
        dict_to_node(_name(dest, opt_t, span)), "_tag", dict_to_node(_ir_const_bool(True, span)), _mk_span(span)
    )
    val = _ir.setattr_stmt(dict_to_node(_name(dest, opt_t, span)), "_val", dict_to_node(made), _mk_span(span))
    lo.prelude.append(_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))
    return res


def _lower_match(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "pattern", "type": {"kind": "str"}},
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "flags",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "re.match")
    opt_t = lo._opt_type(_t_class("Match"), node)
    res = lo._opt_box(None, opt_t, span)
    dest = tacc(res, "id")
    hit = lo._abi_call("re", "match.hit", args, _t_leaf("bool"), "ps_re_match_hit", span)
    made = lo._abi_call("re", "match.make", args, tacc(opt_t, "elem"), "ps_re_match_make", span)
    tag = _ir.setattr_stmt(
        dict_to_node(_name(dest, opt_t, span)), "_tag", dict_to_node(_ir_const_bool(True, span)), _mk_span(span)
    )
    val = _ir.setattr_stmt(dict_to_node(_name(dest, opt_t, span)), "_val", dict_to_node(made), _mk_span(span))
    lo.prelude.append(_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))
    return res


def _lower_fullmatch(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    params = [
        {"name": "pattern", "type": {"kind": "str"}},
        {"name": "string", "type": {"kind": "str"}},
        {
            "name": "flags",
            "type": {"kind": "int"},
            "default": {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        },
    ]
    args = lo._fill_args(node, params, "re.fullmatch")
    opt_t = lo._opt_type(_t_class("Match"), node)
    res = lo._opt_box(None, opt_t, span)
    dest = tacc(res, "id")
    hit = lo._abi_call("re", "fullmatch.hit", args, _t_leaf("bool"), "ps_re_fullmatch_hit", span)
    made = lo._abi_call("re", "fullmatch.make", args, tacc(opt_t, "elem"), "ps_re_fullmatch_make", span)
    tag = _ir.setattr_stmt(
        dict_to_node(_name(dest, opt_t, span)), "_tag", dict_to_node(_ir_const_bool(True, span)), _mk_span(span)
    )
    val = _ir.setattr_stmt(dict_to_node(_name(dest, opt_t, span)), "_val", dict_to_node(made), _mk_span(span))
    lo.prelude.append(_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))
    return res


def _re_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "escape":
        return _lower_escape(lo, node, span)
    elif attr == "compile":
        return _lower_compile(lo, node, span)
    elif attr == "sub":
        return _lower_sub(lo, node, span)
    elif attr == "split":
        return _lower_split(lo, node, span)
    elif attr == "search":
        return _lower_search(lo, node, span)
    elif attr == "match":
        return _lower_match(lo, node, span)
    elif attr == "fullmatch":
        return _lower_fullmatch(lo, node, span)
    lo.fail(node, "PS2001", f"re.{attr} is not in the lowered subset of re")
    raise AssertionError("unreachable")
