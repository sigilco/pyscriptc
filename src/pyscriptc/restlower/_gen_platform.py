"""GENERATED from lowering/platform.toml by scripts/gen_lowering.py - do not edit.

platform call lowering: the host platform identification strings
"""

from __future__ import annotations

import ast
from typing import Any


def _lower_machine(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "platform.machine expects 0 argument(s)")
    return lo._abi_call("platform", "machine", [], {"kind": "str"}, "ps_platform_machine", span)


def _lower_platform(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "platform.platform expects 0 argument(s)")
    return lo._abi_call("platform", "platform", [], {"kind": "str"}, "ps_platform_platform", span)


def _lower_python_version(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "platform.python_version expects 0 argument(s)")
    return lo._abi_call("platform", "python_version", [], {"kind": "str"}, "ps_platform_python_version", span)


def _lower_system(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "platform.system expects 0 argument(s)")
    return lo._abi_call("platform", "system", [], {"kind": "str"}, "ps_platform_system", span)


def _platform_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "machine":
        return _lower_machine(lo, node, span)
    elif attr == "platform":
        return _lower_platform(lo, node, span)
    elif attr == "python_version":
        return _lower_python_version(lo, node, span)
    elif attr == "system":
        return _lower_system(lo, node, span)
    lo.fail(node, "PS2001", f"platform.{attr} is not in the lowered subset of platform")
    raise AssertionError("unreachable")
