"""GENERATED from lowering/posixpath.toml by scripts/gen_lowering.py - do not edit.

posixpath call lowering: the posix flavor of path manipulation - the way CPython's posixpath does it
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc


def _lower_basename(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.basename expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.basename argument is str")
    return lo._abi_call("posixpath", "basename", [arg0], {"kind": "str"}, "ps_path_base", span)


def _lower_dirname(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.dirname expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.dirname argument is str")
    return lo._abi_call("posixpath", "dirname", [arg0], {"kind": "str"}, "ps_path_dir", span)


def _lower_normpath(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.normpath expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.normpath argument is str")
    return lo._abi_call("posixpath", "normpath", [arg0], {"kind": "str"}, "ps_path_norm", span)


def _lower_normcase(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.normcase expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.normcase argument is str")
    return lo._abi_call("posixpath", "normcase", [arg0], {"kind": "str"}, "ps_path_normcase", span)


def _lower_isabs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.isabs expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.isabs argument is str")
    return lo._abi_call("posixpath", "isabs", [arg0], {"kind": "bool"}, "ps_path_isabs", span)


def _lower_abspath(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.abspath expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.abspath argument is str")
    return lo._abi_call("posixpath", "abspath", [arg0], {"kind": "str"}, "ps_path_abs", span)


def _lower_exists(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.exists expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.exists argument is str")
    return lo._abi_call("posixpath", "exists", [arg0], {"kind": "bool"}, "ps_path_exists", span)


def _lower_isfile(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.isfile expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.isfile argument is str")
    return lo._abi_call("posixpath", "isfile", [arg0], {"kind": "bool"}, "ps_path_isfile", span)


def _lower_isdir(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.isdir expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.isdir argument is str")
    return lo._abi_call("posixpath", "isdir", [arg0], {"kind": "bool"}, "ps_path_isdir", span)


def _lower_expanduser(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.expanduser expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.expanduser argument is str")
    return lo._abi_call("posixpath", "expanduser", [arg0], {"kind": "str"}, "ps_path_expanduser", span)


def _lower_expandvars(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.expandvars expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.expandvars argument is str")
    return lo._abi_call("posixpath", "expandvars", [arg0], {"kind": "str"}, "ps_path_expandvars", span)


def _lower_realpath(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.realpath expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.realpath argument is str")
    return lo._abi_call("posixpath", "realpath", [arg0], {"kind": "str"}, "ps_path_realpath", span)


def _lower_getmtime(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.getmtime expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.getmtime argument is str")
    return lo._abi_call("posixpath", "getmtime", [arg0], {"kind": "float"}, "ps_path_getmtime", span)


def _lower_getsize(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.getsize expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.getsize argument is str")
    return lo._abi_call("posixpath", "getsize", [arg0], {"kind": "int"}, "ps_path_getsize", span)


def _lower_getatime(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.getatime expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.getatime argument is str")
    return lo._abi_call("posixpath", "getatime", [arg0], {"kind": "float"}, "ps_path_getatime", span)


def _lower_islink(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "posixpath.islink expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.islink argument is str")
    return lo._abi_call("posixpath", "islink", [arg0], {"kind": "bool"}, "ps_path_islink", span)


def _posixpath_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "basename":
        return _lower_basename(lo, node, span)
    elif attr == "dirname":
        return _lower_dirname(lo, node, span)
    elif attr == "normpath":
        return _lower_normpath(lo, node, span)
    elif attr == "normcase":
        return _lower_normcase(lo, node, span)
    elif attr == "isabs":
        return _lower_isabs(lo, node, span)
    elif attr == "abspath":
        return _lower_abspath(lo, node, span)
    elif attr == "exists":
        return _lower_exists(lo, node, span)
    elif attr == "isfile":
        return _lower_isfile(lo, node, span)
    elif attr == "isdir":
        return _lower_isdir(lo, node, span)
    elif attr == "expanduser":
        return _lower_expanduser(lo, node, span)
    elif attr == "expandvars":
        return _lower_expandvars(lo, node, span)
    elif attr == "realpath":
        return _lower_realpath(lo, node, span)
    elif attr == "getmtime":
        return _lower_getmtime(lo, node, span)
    elif attr == "getsize":
        return _lower_getsize(lo, node, span)
    elif attr == "getatime":
        return _lower_getatime(lo, node, span)
    elif attr == "islink":
        return _lower_islink(lo, node, span)
    lo.fail(node, "PS2001", f"posixpath.{attr} is not in the lowered subset of posixpath")
    raise AssertionError("unreachable")
