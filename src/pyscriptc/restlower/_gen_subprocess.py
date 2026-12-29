"""GENERATED from lowering/subprocess.toml by scripts/gen_lowering.py - do not edit.

subprocess call lowering: the synchronous child-process capture row
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_check_output(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "subprocess.check_output expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "list" or tacc(tacc(tacc(arg0, "type"), "elem"), "kind") != "str":
        lo.fail(node, "PS1003", f"subprocess.check_output argument is {_show(tacc(arg0, 'type'))}, expected list[str]")
    return lo._abi_call("subprocess", "check_output", [arg0], {"kind": "bytes"}, "ps_island_check_output", span)


def _subprocess_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "check_output":
        return _lower_check_output(lo, node, span)
    lo.fail(node, "PS2001", f"subprocess.{attr} is not in the lowered subset of subprocess")
    raise AssertionError("unreachable")
