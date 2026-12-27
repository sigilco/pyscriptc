"""GENERATED from lowering/unicodedata.toml by scripts/gen_lowering.py - do not edit.

unicodedata call lowering: the Unicode character database lookups
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.tacc import tacc


def _lower_bidirectional(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.bidirectional expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.bidirectional argument is str")
    return lo._abi_call("unicodedata", "bidirectional", [arg0], {"kind": "str"}, "ps_unicode_bidirectional", span)


def _lower_category(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.category expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.category argument is str")
    return lo._abi_call("unicodedata", "category", [arg0], {"kind": "str"}, "ps_unicode_category", span)


def _lower_combining(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.combining expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.combining argument is str")
    return lo._abi_call("unicodedata", "combining", [arg0], {"kind": "int"}, "ps_unicode_combining", span)


def _lower_decimal(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.decimal expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.decimal argument is str")
    return lo._abi_call("unicodedata", "decimal", [arg0], {"kind": "int"}, "ps_unicode_decimal", span)


def _lower_decomposition(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.decomposition expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.decomposition argument is str")
    return lo._abi_call("unicodedata", "decomposition", [arg0], {"kind": "str"}, "ps_unicode_decomposition", span)


def _lower_digit(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.digit expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.digit argument is str")
    return lo._abi_call("unicodedata", "digit", [arg0], {"kind": "int"}, "ps_unicode_digit", span)


def _lower_east_asian_width(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.east_asian_width expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.east_asian_width argument is str")
    return lo._abi_call("unicodedata", "east_asian_width", [arg0], {"kind": "str"}, "ps_unicode_east_asian_width", span)


def _lower_is_normalized(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "unicodedata.is_normalized expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.is_normalized argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.is_normalized argument is str")
    return lo._abi_call(
        "unicodedata", "is_normalized", [arg0, arg1], {"kind": "bool"}, "ps_unicode_is_normalized", span
    )


def _lower_lookup(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["name"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.lookup expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.lookup argument is str")
    return lo._abi_call("unicodedata", "lookup", [arg0], {"kind": "str"}, "ps_unicode_lookup", span)


def _lower_mirrored(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["chr"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "unicodedata.mirrored expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.mirrored argument is str")
    return lo._abi_call("unicodedata", "mirrored", [arg0], {"kind": "int"}, "ps_unicode_mirrored", span)


def _lower_normalize(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "unicodedata.normalize expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.normalize argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "unicodedata.normalize argument is str")
    return lo._abi_call("unicodedata", "normalize", [arg0, arg1], {"kind": "str"}, "ps_unicode_normalize", span)


def _lower_numeric(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "unicodedata.numeric expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"unicodedata.numeric argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("unicodedata", "numeric", [arg0], {"kind": "float"}, "ps_unicode_numeric", span)


def _unicodedata_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "bidirectional":
        return _lower_bidirectional(lo, node, span)
    elif attr == "category":
        return _lower_category(lo, node, span)
    elif attr == "combining":
        return _lower_combining(lo, node, span)
    elif attr == "decimal":
        return _lower_decimal(lo, node, span)
    elif attr == "decomposition":
        return _lower_decomposition(lo, node, span)
    elif attr == "digit":
        return _lower_digit(lo, node, span)
    elif attr == "east_asian_width":
        return _lower_east_asian_width(lo, node, span)
    elif attr == "is_normalized":
        return _lower_is_normalized(lo, node, span)
    elif attr == "lookup":
        return _lower_lookup(lo, node, span)
    elif attr == "mirrored":
        return _lower_mirrored(lo, node, span)
    elif attr == "normalize":
        return _lower_normalize(lo, node, span)
    elif attr == "numeric":
        return _lower_numeric(lo, node, span)
    lo.fail(node, "PS2001", f"unicodedata.{attr} is not in the lowered subset of unicodedata")
    raise AssertionError("unreachable")
