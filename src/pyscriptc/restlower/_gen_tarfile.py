"""GENERATED from lowering/tarfile.toml by scripts/gen_lowering.py - do not edit.

tarfile call lowering: the tar archive recognition
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_is_tarfile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["name"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "tarfile.is_tarfile expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "tarfile.is_tarfile argument is str")
    return lo._abi_call("tarfile", "is_tarfile", [arg0], {"kind": "bool"}, "ps_tarfile_is_tarfile", span)


def _tarfile_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "is_tarfile":
        return _lower_is_tarfile(lo, node, span)
    lo.fail(node, "PS2001", f"tarfile.{attr} is not in the lowered subset of tarfile")
    raise AssertionError("unreachable")
