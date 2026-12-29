"""GENERATED from lowering/warnings.toml by scripts/gen_lowering.py - do not edit.

warnings call lowering: the warning emission
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_warn(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["message"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "warnings.warn expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"warnings.warn argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("warnings", "warn", [arg0], {"kind": "none"}, "ps_warn", span)


def _warnings_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "warn":
        return _lower_warn(lo, node, span)
    lo.fail(node, "PS2001", f"warnings.{attr} is not in the lowered subset of warnings")
    raise AssertionError("unreachable")
