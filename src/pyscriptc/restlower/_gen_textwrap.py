"""GENERATED from lowering/textwrap.toml by scripts/gen_lowering.py - do not edit.

textwrap call lowering: the text wrapping and indentation helpers
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_dedent(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["text"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "textwrap.dedent expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "textwrap.dedent argument is str")
    return lo._abi_call("textwrap", "dedent", [arg0], {"kind": "str"}, "ps_wrap_dedent", span)


def _lower_indent(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "textwrap.indent expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "textwrap.indent argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "textwrap.indent argument is str")
    return lo._abi_call("textwrap", "indent", [arg0, arg1], {"kind": "str"}, "ps_wrap_indent", span)


def _textwrap_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "dedent":
        return _lower_dedent(lo, node, span)
    elif attr == "indent":
        return _lower_indent(lo, node, span)
    lo.fail(node, "PS2001", f"textwrap.{attr} is not in the lowered subset of textwrap")
    raise AssertionError("unreachable")
