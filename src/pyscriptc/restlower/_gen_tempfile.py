"""GENERATED from lowering/tempfile.toml by scripts/gen_lowering.py - do not edit.

tempfile call lowering: the temporary file and directory creation
"""

from __future__ import annotations

import ast
from typing import Any


def _lower_gettempdir(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "tempfile.gettempdir expects 0 argument(s)")
    return lo._abi_call("tempfile", "gettempdir", [], {"kind": "str"}, "ps_temp_getdir", span)


def _lower_gettempprefix(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "tempfile.gettempprefix expects 0 argument(s)")
    return lo._abi_call("tempfile", "gettempprefix", [], {"kind": "str"}, "ps_temp_prefix", span)


def _lower_mkdtemp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "tempfile.mkdtemp expects 0 argument(s)")
    return lo._abi_call("tempfile", "mkdtemp", [], {"kind": "str"}, "ps_temp_mkdtemp", span)


def _tempfile_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "gettempdir":
        return _lower_gettempdir(lo, node, span)
    elif attr == "gettempprefix":
        return _lower_gettempprefix(lo, node, span)
    elif attr == "mkdtemp":
        return _lower_mkdtemp(lo, node, span)
    lo.fail(node, "PS2001", f"tempfile.{attr} is not in the lowered subset of tempfile")
    raise AssertionError("unreachable")
