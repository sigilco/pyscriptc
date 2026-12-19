"""GENERATED from lowering/secrets.toml by scripts/gen_lowering.py - do not edit.

secrets call lowering: draws from the host entropy source, as CPython does via SystemRandom
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc
from pyscriptc.restlower._shared import _const_int


def _lower_token_hex(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["nbytes"])
    if slots[0] is None:
        arg0 = _const_int(32, span)
    else:
        arg0 = lo._expr(slots[0])
        if not (tacc(arg0, "kind") == "const" and tacc(tacc(arg0, "type"), "kind") == "int"):
            lo.fail(node, "PS1003", "secrets.token_hex count is a constant int")
    return lo._abi_call("secrets", "token_hex", [arg0], {"kind": "str"}, "ps_secrets_token_hex", span)


def _lower_token_bytes(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["nbytes"])
    if slots[0] is None:
        arg0 = _const_int(32, span)
    else:
        arg0 = lo._expr(slots[0])
        if not (tacc(arg0, "kind") == "const" and tacc(tacc(arg0, "type"), "kind") == "int"):
            lo.fail(node, "PS1003", "secrets.token_bytes count is a constant int")
    return lo._abi_call("secrets", "token_bytes", [arg0], {"kind": "bytes"}, "ps_secrets_token_bytes", span)


def _lower_token_urlsafe(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["nbytes"])
    if slots[0] is None:
        arg0 = _const_int(32, span)
    else:
        arg0 = lo._expr(slots[0])
        if not (tacc(arg0, "kind") == "const" and tacc(tacc(arg0, "type"), "kind") == "int"):
            lo.fail(node, "PS1003", "secrets.token_urlsafe count is a constant int")
    return lo._abi_call("secrets", "token_urlsafe", [arg0], {"kind": "str"}, "ps_secrets_token_urlsafe", span)


def _lower_randbelow(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["exclusive_upper_bound"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "secrets.randbelow expects a bound argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "secrets.randbelow argument is int")
    return lo._abi_call("secrets", "randbelow", [arg0], {"kind": "int"}, "ps_secrets_randbelow", span)


def _secrets_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "token_hex":
        return _lower_token_hex(lo, node, span)
    elif attr == "token_bytes":
        return _lower_token_bytes(lo, node, span)
    elif attr == "token_urlsafe":
        return _lower_token_urlsafe(lo, node, span)
    elif attr == "randbelow":
        return _lower_randbelow(lo, node, span)
    lo.fail(node, "PS2001", f"secrets.{attr} is not in the lowered subset of secrets")
    raise AssertionError("unreachable")
