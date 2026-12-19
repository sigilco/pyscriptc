"""GENERATED from lowering/zipfile.toml by scripts/gen_lowering.py - do not edit.

zipfile call lowering: the zip archive recognition
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_is_zipfile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["name"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "zipfile.is_zipfile expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "zipfile.is_zipfile argument is str")
    return lo._abi_call("zipfile", "is_zipfile", [arg0], {"kind": "bool"}, "ps_zipfile_is_zipfile", span)


def _zipfile_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "is_zipfile":
        return _lower_is_zipfile(lo, node, span)
    lo.fail(node, "PS2001", f"zipfile.{attr} is not in the lowered subset of zipfile")
    raise AssertionError("unreachable")
