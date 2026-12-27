"""GENERATED from lowering/shutil.toml by scripts/gen_lowering.py - do not edit.

shutil call lowering: the high-level file operations
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _const_bool
from pyscriptc.tacc import tacc


def _lower_copy(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "shutil.copy expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copy argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copy argument is str")
    return lo._abi_call("shutil", "copy", [arg0, arg1], {"kind": "str"}, "ps_shutil_copy", span)


def _lower_copy2(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "shutil.copy2 expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copy2 argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copy2 argument is str")
    return lo._abi_call("shutil", "copy2", [arg0, arg1], {"kind": "str"}, "ps_shutil_copy2", span)


def _lower_copyfile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "shutil.copyfile expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copyfile argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copyfile argument is str")
    return lo._abi_call("shutil", "copyfile", [arg0, arg1], {"kind": "str"}, "ps_shutil_copyfile", span)


def _lower_copytree(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "shutil.copytree expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copytree argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.copytree argument is str")
    return lo._abi_call("shutil", "copytree", [arg0, arg1], {"kind": "str"}, "ps_shutil_copytree", span)


def _lower_move(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "shutil.move expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.move argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "shutil.move argument is str")
    return lo._abi_call("shutil", "move", [arg0, arg1], {"kind": "str"}, "ps_shutil_move", span)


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


def _lower_get_terminal_size(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "shutil.get_terminal_size expects 0 argument(s)")
    return lo._abi_call(
        "shutil",
        "get_terminal_size",
        [],
        {"kind": "class", "name": "TerminalSize"},
        "ps_shutil_get_terminal_size",
        span,
    )


def _shutil_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "copy":
        return _lower_copy(lo, node, span)
    elif attr == "copy2":
        return _lower_copy2(lo, node, span)
    elif attr == "copyfile":
        return _lower_copyfile(lo, node, span)
    elif attr == "copytree":
        return _lower_copytree(lo, node, span)
    elif attr == "move":
        return _lower_move(lo, node, span)
    elif attr == "rmtree":
        return _lower_rmtree(lo, node, span)
    elif attr == "get_terminal_size":
        return _lower_get_terminal_size(lo, node, span)
    lo.fail(node, "PS2001", f"shutil.{attr} is not in the lowered subset of shutil")
    raise AssertionError("unreachable")
