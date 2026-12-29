"""GENERATED from lowering/socket.toml by scripts/gen_lowering.py - do not edit.

socket call lowering: the socket fixed shape
"""

from __future__ import annotations

import ast
from typing import Any


def _lower_gethostname(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "socket.gethostname expects 0 argument(s)")
    return lo._abi_call("socket", "gethostname", [], {"kind": "str"}, "ps_island_hostname", span)


def _socket_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "gethostname":
        return _lower_gethostname(lo, node, span)
    lo.fail(node, "PS2001", f"socket.{attr} is not in the lowered subset of socket")
    raise AssertionError("unreachable")
