"""GENERATED from lowering/inspect.toml by scripts/gen_lowering.py - do not edit.

inspect call lowering: the inspect fixed shape
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_cleandoc(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["doc"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "inspect.cleandoc expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"inspect.cleandoc argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("inspect", "cleandoc", [arg0], {"kind": "str"}, "ps_island_cleandoc", span)


def _inspect_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "cleandoc":
        return _lower_cleandoc(lo, node, span)
    lo.fail(node, "PS2001", f"inspect.{attr} is not in the lowered subset of inspect")
    raise AssertionError("unreachable")
