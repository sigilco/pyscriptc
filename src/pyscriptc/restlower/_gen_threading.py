"""GENERATED from lowering/threading.toml by scripts/gen_lowering.py - do not edit.

threading call lowering: the threading fixed shape
"""

from __future__ import annotations

import ast
from typing import Any


def _lower_active_count(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "threading.active_count expects 0 argument(s)")
    return lo._abi_call("threading", "active_count", [], {"kind": "int"}, "ps_thread_active_count", span)


def _threading_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "active_count":
        return _lower_active_count(lo, node, span)
    lo.fail(node, "PS2001", f"threading.{attr} is not in the lowered subset of threading")
    raise AssertionError("unreachable")
