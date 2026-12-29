"""GENERATED from lowering/logging.toml by scripts/gen_lowering.py - do not edit.

logging call lowering: the root convenience logging calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_getLogger(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "logging.getLogger expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"logging.getLogger argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("logging", "getLogger", [arg0], {"kind": "class", "name": "Logger"}, "ps_log_new_ptr", span)


def _lower_debug(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "logging.debug expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"logging.debug argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("logging", "debug", [arg0], {"kind": "none"}, "ps_island_log_debug", span)


def _lower_info(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "logging.info expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"logging.info argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("logging", "info", [arg0], {"kind": "none"}, "ps_island_log_info", span)


def _lower_warning(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "logging.warning expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"logging.warning argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("logging", "warning", [arg0], {"kind": "none"}, "ps_island_log_warning", span)


def _lower_error(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "logging.error expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"logging.error argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("logging", "error", [arg0], {"kind": "none"}, "ps_island_log_error", span)


def _lower_critical(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "logging.critical expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"logging.critical argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("logging", "critical", [arg0], {"kind": "none"}, "ps_island_log_critical", span)


def _logging_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "getLogger":
        return _lower_getLogger(lo, node, span)
    elif attr == "debug":
        return _lower_debug(lo, node, span)
    elif attr == "info":
        return _lower_info(lo, node, span)
    elif attr == "warning":
        return _lower_warning(lo, node, span)
    elif attr == "error":
        return _lower_error(lo, node, span)
    elif attr == "critical":
        return _lower_critical(lo, node, span)
    lo.fail(node, "PS2001", f"logging.{attr} is not in the lowered subset of logging")
    raise AssertionError("unreachable")
