"""GENERATED from lowering/pathlib.toml by scripts/gen_lowering.py - do not edit.

pathlib call lowering: the object-oriented filesystem paths
"""

from __future__ import annotations

import ast
from typing import Any


def _lower_Path_cwd(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "pathlib.Path.cwd expects 0 argument(s)")
    return lo._abi_call("pathlib", "Path.cwd", [], {"kind": "class", "name": "Path"}, "ps_path_cwd", span)


def _lower_Path_home(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "pathlib.Path.home expects 0 argument(s)")
    return lo._abi_call("pathlib", "Path.home", [], {"kind": "class", "name": "Path"}, "ps_path_home", span)


def _pathlib_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "Path.cwd":
        return _lower_Path_cwd(lo, node, span)
    elif attr == "Path.home":
        return _lower_Path_home(lo, node, span)
    lo.fail(node, "PS2001", f"pathlib.{attr} is not in the lowered subset of pathlib")
    raise AssertionError("unreachable")
