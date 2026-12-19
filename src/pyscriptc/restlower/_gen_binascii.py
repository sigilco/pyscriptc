"""GENERATED from lowering/binascii.toml by scripts/gen_lowering.py - do not edit.

binascii call lowering: hexadecimal codec of bytes, the way CPython's binascii does
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_hexlify(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["data"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "binascii.hexlify expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "bytes":
        lo.fail(node, "PS1003", "binascii.hexlify argument is bytes")
    return lo._abi_call("binascii", "hexlify", [arg0], {"kind": "bytes"}, "ps_bin_hexlify", span)


def _lower_unhexlify(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["hexstr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "binascii.unhexlify expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "binascii.unhexlify argument is str")
    return lo._abi_call("binascii", "unhexlify", [arg0], {"kind": "bytes"}, "ps_bin_unhexlify", span)


def _binascii_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "hexlify":
        return _lower_hexlify(lo, node, span)
    elif attr == "unhexlify":
        return _lower_unhexlify(lo, node, span)
    lo.fail(node, "PS2001", f"binascii.{attr} is not in the lowered subset of binascii")
    raise AssertionError("unreachable")
