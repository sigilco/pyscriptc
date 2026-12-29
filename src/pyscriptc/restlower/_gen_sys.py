"""GENERATED from lowering/sys.toml by scripts/gen_lowering.py - do not edit.

sys call lowering: the standard stream read, write and flush calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_stdout_write(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "sys.stdout.write expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"sys.stdout.write argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("sys", "stdout.write", [arg0], {"kind": "int"}, "ps_stdout_write", span)


def _lower_stderr_write(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "sys.stderr.write expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"sys.stderr.write argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("sys", "stderr.write", [arg0], {"kind": "int"}, "ps_stderr_write", span)


def _lower_stdin_readline(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "sys.stdin.readline expects 0 argument(s)")
    return lo._abi_call("sys", "stdin.readline", [], {"kind": "str"}, "ps_stdin_readline", span)


def _lower_stdout_flush(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "sys.stdout.flush expects 0 argument(s)")
    return lo._abi_call("sys", "stdout.flush", [], {"kind": "none"}, "ps_stdout_flush", span)


def _lower_stderr_flush(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "sys.stderr.flush expects 0 argument(s)")
    return lo._abi_call("sys", "stderr.flush", [], {"kind": "none"}, "ps_stderr_flush", span)


def _sys_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "stdout.write":
        return _lower_stdout_write(lo, node, span)
    elif attr == "stderr.write":
        return _lower_stderr_write(lo, node, span)
    elif attr == "stdin.readline":
        return _lower_stdin_readline(lo, node, span)
    elif attr == "stdout.flush":
        return _lower_stdout_flush(lo, node, span)
    elif attr == "stderr.flush":
        return _lower_stderr_flush(lo, node, span)
    lo.fail(node, "PS2001", f"sys.{attr} is not in the lowered subset of sys")
    raise AssertionError("unreachable")
