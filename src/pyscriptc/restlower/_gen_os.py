"""GENERATED from lowering/os.toml by scripts/gen_lowering.py - do not edit.

os call lowering: the fixed-shape slice of the operating system interface
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _const_bool
from pyscriptc.tacc import tacc


def _lower_makedirs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path", "exist_ok"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.makedirs expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.makedirs argument is str")
    if slots[1] is None:
        arg1 = _const_bool(False, span)
    else:
        arg1 = lo._expr(slots[1])
    if tacc(tacc(arg1, "type"), "kind") != "bool":
        lo.fail(node, "PS1003", "os.makedirs exist_ok is bool")
    return lo._abi_call("os", "makedirs", [arg0, arg1], {"kind": "none"}, "ps_os_makedirs_ok", span)


def _os_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "makedirs":
        return _lower_makedirs(lo, node, span)
    lo.fail(node, "PS2001", f"os.{attr} is not in the lowered subset of os")
    raise AssertionError("unreachable")
