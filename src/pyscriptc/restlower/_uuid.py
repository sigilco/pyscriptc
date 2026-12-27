"""uuid escape and attribute lowering.

Most module-member calls are generated from `lowering/uuid.toml`. `uuid5`
stays handwritten for now because its parameter-named type diagnostics are
part of the frozen typed-IR corpus. This file also keeps `.hex` on a lowered
uuid call result: the canonical text without the dashes, which is what
CPython's `.hex` holds. The `.int`, `.urn` and `.bytes` forms stay refused.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc, tget


def uuid_hex_attr(lo: Any, obj: dict[str, Any], name: str, span: dict[str, Any]) -> dict[str, Any] | None:
    """`.hex` on a lowered uuid call result, or None for another attribute.

    The lowerer's attribute walk calls this before the plain-str refusal, so
    `uuid4().hex` reads the way CPython's does without claiming `str` has a
    `.hex`: the receiver must be a uuid call expression.
    """
    if name != "hex":
        return None
    callee = tget(obj, "callee") or {}
    if tget(callee, "module") != "uuid" or tget(callee, "name") not in {"uuid1", "uuid4", "uuid5", "UUID"}:
        return None
    return lo._abi_call("uuid", "hex", [obj], {"kind": "str"}, "ps_uuid_hex", span)


def _text_arg(lo: Any, node: ast.AST, value: dict[str, Any], what: str) -> dict[str, Any]:
    if tacc(tacc(value, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"{what} argument is str")
    return value


def _uuid5_call(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`uuid5(namespace, name)` with the parameter-named type diagnostics."""
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "uuid.uuid5 expects 2 argument(s)")
    namespace = _text_arg(lo, node, lo._expr(node.args[0]), "uuid.uuid5 namespace")
    name = _text_arg(lo, node, lo._expr(node.args[1]), "uuid.uuid5 name")
    return lo._abi_call("uuid", "uuid5", [namespace, name], {"kind": "str"}, "ps_uuid5", span)
