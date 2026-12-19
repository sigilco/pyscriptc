"""GENERATED from lowering/shutil.toml by scripts/gen_lowering.py - do not edit.

shutil call lowering: the high-level file operations
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _const_bool
from pyscriptc.tacc import tacc


def _lower_rmtree(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path", "ignore_errors"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "shutil.rmtree expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.rmtree argument is str")
    if slots[1] is None:
        arg1 = _const_bool(False, span)
    else:
        arg1 = lo._expr(slots[1])
    if tacc(tacc(arg1, "type"), "kind") != "bool":
        lo.fail(node, "PS1003", "shutil.rmtree ignore_errors is bool")
    return lo._abi_call("shutil", "rmtree", [arg0, arg1], {"kind": "none"}, "ps_shutil_rmtree_ignore", span)


def _shutil_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "rmtree":
        return _lower_rmtree(lo, node, span)
    lo.fail(node, "PS2001", f"shutil.{attr} is not in the lowered subset of shutil")
    raise AssertionError("unreachable")
