"""GENERATED from lowering/html.toml by scripts/gen_lowering.py - do not edit.

html call lowering: the html entity helpers
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_unescape(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["s"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "html.unescape expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "html.unescape argument is str")
    return lo._abi_call("html", "unescape", [arg0], {"kind": "str"}, "ps_html_unescape", span)


def _html_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "unescape":
        return _lower_unescape(lo, node, span)
    lo.fail(node, "PS2001", f"html.{attr} is not in the lowered subset of html")
    raise AssertionError("unreachable")
