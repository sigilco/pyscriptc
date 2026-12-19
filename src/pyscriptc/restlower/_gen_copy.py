"""GENERATED from lowering/copy.toml by scripts/gen_lowering.py - do not edit.

copy call lowering: shallow and deep copy operations
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_copy(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "copy.copy expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    kind = tacc(tacc(arg0, "type"), "kind")
    if kind == "int" or kind == "float" or kind == "bool" or kind == "str" or kind == "bytes":
        return arg0
    elif kind == "list":
        return lo._abi_call("copy", "copy", [arg0], tacc(arg0, "type"), "ps_copy_seq", span)
    elif kind == "dict":
        return lo._abi_call("copy", "copy", [arg0], tacc(arg0, "type"), "ps_copy_map", span)
    lo.fail(node, "PS2001", f"copy.copy is not lowered for {kind}")
    raise AssertionError("unreachable")


def _copy_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "copy":
        return _lower_copy(lo, node, span)
    lo.fail(node, "PS2001", f"copy.{attr} is not in the lowered subset of copy")
    raise AssertionError("unreachable")
