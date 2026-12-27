"""GENERATED from lowering/os.toml by scripts/gen_lowering.py - do not edit.

os call lowering: the fixed-shape slice of the operating system interface
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.restlower._shared import _const_bool
from pyscriptc.tacc import tacc


def _lower_getcwd(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "os.getcwd expects 0 argument(s)")
    return lo._abi_call("os", "getcwd", [], {"kind": "str"}, "ps_os_getcwd", span)


def _lower_getpid(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "os.getpid expects 0 argument(s)")
    return lo._abi_call("os", "getpid", [], {"kind": "int"}, "ps_os_getpid", span)


def _lower_fspath(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.fspath expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.fspath argument is str")
    return lo._abi_call("os", "fspath", [arg0], {"kind": "str"}, "ps_os_fspath", span)


def _lower_readlink(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.readlink expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.readlink argument is str")
    return lo._abi_call("os", "readlink", [arg0], {"kind": "str"}, "ps_os_readlink", span)


def _lower_access(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.access expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.access argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.access argument is int")
    return lo._abi_call("os", "access", [arg0, arg1], {"kind": "bool"}, "ps_os_access", span)


def _lower_chmod(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.chmod expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.chmod argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.chmod argument is int")
    return lo._abi_call("os", "chmod", [arg0, arg1], {"kind": "none"}, "ps_os_chmod", span)


def _lower_kill(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.kill expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.kill argument is int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.kill argument is int")
    return lo._abi_call("os", "kill", [arg0, arg1], {"kind": "none"}, "ps_os_kill", span)


def _lower_killpg(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.killpg expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.killpg argument is int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.killpg argument is int")
    return lo._abi_call("os", "killpg", [arg0, arg1], {"kind": "none"}, "ps_os_killpg", span)


def _lower_rename(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.rename expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.rename argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.rename argument is str")
    return lo._abi_call("os", "rename", [arg0, arg1], {"kind": "none"}, "ps_os_rename", span)


def _lower_symlink(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.symlink expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.symlink argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.symlink argument is str")
    return lo._abi_call("os", "symlink", [arg0, arg1], {"kind": "none"}, "ps_os_symlink", span)


def _lower_replace(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.replace expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.replace argument is str")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.replace argument is str")
    return lo._abi_call("os", "replace", [arg0, arg1], {"kind": "none"}, "ps_os_replace", span)


def _lower_remove(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.remove expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.remove argument is str")
    return lo._abi_call("os", "remove", [arg0], {"kind": "none"}, "ps_os_remove", span)


def _lower_unlink(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.unlink expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.unlink argument is str")
    return lo._abi_call("os", "unlink", [arg0], {"kind": "none"}, "ps_os_remove", span)


def _lower_chdir(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.chdir expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.chdir argument is str")
    return lo._abi_call("os", "chdir", [arg0], {"kind": "none"}, "ps_os_chdir", span)


def _lower_mkdir(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.mkdir expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.mkdir argument is str")
    return lo._abi_call("os", "mkdir", [arg0], {"kind": "none"}, "ps_os_mkdir", span)


def _lower_rmdir(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.rmdir expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.rmdir argument is str")
    return lo._abi_call("os", "rmdir", [arg0], {"kind": "none"}, "ps_os_rmdir", span)


def _lower_removedirs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.removedirs expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.removedirs argument is str")
    return lo._abi_call("os", "removedirs", [arg0], {"kind": "none"}, "ps_os_removedirs", span)


def _lower_utime(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.utime expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.utime argument is str")
    return lo._abi_call("os", "utime", [arg0], {"kind": "none"}, "ps_os_utime", span)


def _lower_close(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["fd"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.close expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.close argument is int")
    return lo._abi_call("os", "close", [arg0], {"kind": "none"}, "ps_os_close", span)


def _lower_write(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.write expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", "os.write argument is int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "bytes":
        lo.fail(node, "PS1003", "os.write argument is bytes")
    return lo._abi_call("os", "write", [arg0, arg1], {"kind": "int"}, "ps_os_write", span)


def _lower_system(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["command"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.system expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.system argument is str")
    return lo._abi_call("os", "system", [arg0], {"kind": "int"}, "ps_os_system", span)


def _lower_listdir(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "os.listdir expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"os.listdir argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("os", "listdir", [arg0], {"kind": "list", "elem": {"kind": "str"}}, "ps_os_listdir", span)


def _lower_stat(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "os.stat expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"os.stat argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("os", "stat", [arg0], {"kind": "class", "name": "Stat"}, "ps_os_stat", span)


def _lower_fstat(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "os.fstat expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"os.fstat argument is {_show(tacc(arg0, 'type'))}, expected int")
    return lo._abi_call("os", "fstat", [arg0], {"kind": "class", "name": "Stat"}, "ps_os_fstat", span)


def _lower_lstat(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "os.lstat expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", f"os.lstat argument is {_show(tacc(arg0, 'type'))}, expected str")
    return lo._abi_call("os", "lstat", [arg0], {"kind": "class", "name": "Stat"}, "ps_os_lstat", span)


def _lower_makedirs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    slots = lo._place_nodes(node, ["path", "exist_ok"])
    if slots[0] is None:
        lo.fail(node, "PS2003", "os.makedirs expects an argument")
    arg0 = lo._expr(slots[0])
    if tacc(tacc(arg0, "type"), "kind") != "str":
        lo.fail(node, "PS1003", "os.makedirs argument is str")
    if slots[1] is None:
        arg1 = _const_bool(False, span)
    else:
        arg1 = lo._expr(slots[1])
    if tacc(tacc(arg1, "type"), "kind") != "bool":
        lo.fail(node, "PS1003", "os.makedirs exist_ok is bool")
    return lo._abi_call("os", "makedirs", [arg0, arg1], {"kind": "none"}, "ps_os_makedirs_ok", span)


def _os_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "getcwd":
        return _lower_getcwd(lo, node, span)
    elif attr == "getpid":
        return _lower_getpid(lo, node, span)
    elif attr == "fspath":
        return _lower_fspath(lo, node, span)
    elif attr == "readlink":
        return _lower_readlink(lo, node, span)
    elif attr == "access":
        return _lower_access(lo, node, span)
    elif attr == "chmod":
        return _lower_chmod(lo, node, span)
    elif attr == "kill":
        return _lower_kill(lo, node, span)
    elif attr == "killpg":
        return _lower_killpg(lo, node, span)
    elif attr == "rename":
        return _lower_rename(lo, node, span)
    elif attr == "symlink":
        return _lower_symlink(lo, node, span)
    elif attr == "replace":
        return _lower_replace(lo, node, span)
    elif attr == "remove":
        return _lower_remove(lo, node, span)
    elif attr == "unlink":
        return _lower_unlink(lo, node, span)
    elif attr == "chdir":
        return _lower_chdir(lo, node, span)
    elif attr == "mkdir":
        return _lower_mkdir(lo, node, span)
    elif attr == "rmdir":
        return _lower_rmdir(lo, node, span)
    elif attr == "removedirs":
        return _lower_removedirs(lo, node, span)
    elif attr == "utime":
        return _lower_utime(lo, node, span)
    elif attr == "close":
        return _lower_close(lo, node, span)
    elif attr == "write":
        return _lower_write(lo, node, span)
    elif attr == "system":
        return _lower_system(lo, node, span)
    elif attr == "listdir":
        return _lower_listdir(lo, node, span)
    elif attr == "stat":
        return _lower_stat(lo, node, span)
    elif attr == "fstat":
        return _lower_fstat(lo, node, span)
    elif attr == "lstat":
        return _lower_lstat(lo, node, span)
    elif attr == "makedirs":
        return _lower_makedirs(lo, node, span)
    lo.fail(node, "PS2001", f"os.{attr} is not in the lowered subset of os")
    raise AssertionError("unreachable")
