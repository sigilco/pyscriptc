"""sys, os, atexit, importlib.resources and unicodedata lowering."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import (
    _class,
    _const_int,
    _const_text,
    _node_id,
    _node_type,
    _node_type_kind,
    _t_leaf,
    _type_name,
)
from pyscriptc.tacc import tset


def _shutil_which(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`shutil.which(cmd)` -> the tagged `str | None`.

    CPython returns the path of the first executable found walking PATH, or
    None when there is none. The runtime call reports the hit as a flag and
    fills the path buffer only on a hit, so the tagged optional follows the
    same hit-then-fill shape as `os.getenv` and `re.search`.
    """
    from pyscriptc.lower._call_attr import _if_node, _opt_fill

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "shutil.which expects 1 argument(s)")
    cmd = lo._expr(node.args[0])
    if _node_type_kind(cmd) != "str":
        lo.fail(node, "PS1003", "shutil.which takes str arguments")
    opt_t = lo._opt_type(_t_leaf("str"), node)
    res = lo._opt_box(None, opt_t, span)
    dest = _node_id(res)
    hit = lo._abi_call("shutil", "which.hit", [cmd], _t_leaf("bool"), "ps_shutil_which_hit", span)
    got = lo._abi_call("shutil", "which.get", [cmd], _t_leaf("str"), "ps_shutil_which_get", span)
    lo.prelude.append(_if_node(hit, _opt_fill(dest, opt_t, got, span), [], span))
    return res


def _getenv(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    args = [lo._expr(arg) for arg in node.args]
    for arg in args:
        if _node_type_kind(arg) != "str":
            lo.fail(node, "PS1003", "os.getenv takes str arguments")
    if len(args) == 1:
        return lo._opt_env_get(node, args[0], span)
    if len(args) == 2:
        return lo._abi_call("os", "getenv", args, _t_leaf("str"), "ps_os_getenv_or", span)
    lo.fail(node, "PS2003", "os.getenv expects 1 or 2 argument(s)")
    raise AssertionError("unreachable")


def _getrefcount(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`sys.getrefcount(obj)` for the heap-object kinds (issue #2485).

    The count bits of the object's first word, the caller's own live
    reference included - CPython's +1 shape without any adjustment, and
    immortals reading all-ones the way CPython 3.12+ answers for its
    immortals. The heap-object kinds are the ones the call boundary passes
    as the object pointer: list, dict, set, tuple and class instances. The
    scalar and str/bytes kinds marshal by value, so their backing count is
    not visible at the boundary - those fence until the per-kind slice.
    """
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "sys.getrefcount expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    kind = _node_type_kind(arg)
    if kind in {"str", "bytes"}:
        # The str/bytes arm: the value crosses the boundary as the (len,
        # data) pair and the backing's rc word rides 8 bytes ahead of the
        # data pointer, the same arithmetic the release path uses.
        return lo._abi_call("sys", "getrefcount", [arg], _t_leaf("int"), "ps_sys_getrefcount_str", span)
    if kind not in {"list", "dict", "tuple", "class"}:
        lo.fail(
            node,
            "PS2002",
            "sys.getrefcount is lowered for str, bytes and the heap-object kinds (list, dict, set, tuple, "
            "class instances); the scalar kinds marshal by value and have no backing count at the boundary",
        )
    return lo._abi_call("sys", "getrefcount", [arg], _t_leaf("int"), "ps_sys_getrefcount", span)


def _exit(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`sys.exit(status)`.

    An int is the process status. A str is CPython's `SystemExit(str)`: the
    uncaught handler writes the message to stderr and exits 1 (issue #645),
    and an `except SystemExit` still catches it. The str form rides the
    SystemExit raise path so both rules hold.
    """
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "sys.exit expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    kind = _node_type_kind(arg)
    if kind == "int":
        return lo._abi_call("sys", "exit", [arg], _t_leaf("none"), "exit", span)
    if kind == "str":
        expr = lo._abi_call("sys", "exit", [arg], _t_leaf("none"), "", span)
        tset(expr, "exitMessage", True)
        return expr
    lo.fail(node, "PS1003", "sys.exit argument is an int or a str")
    raise AssertionError("unreachable")


def _unicode_name(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if not 1 <= len(node.args) <= 2:
        lo.fail(node, "PS2003", "unicodedata.name expects 1 or 2 argument(s)")
    char = lo._expr(node.args[0])
    if _node_type_kind(char) != "str":
        lo.fail(node, "PS1003", "unicodedata.name argument is str")
    if len(node.args) == 2:
        default = lo._expr(node.args[1])
        if _node_type_kind(default) != "str":
            lo.fail(node, "PS1003", "unicodedata.name default is str")
        has = _const_int(1, span)
    else:
        default = _const_text("", "str", span)
        has = _const_int(0, span)
    return lo._abi_call("unicodedata", "name", [char, has, default], _t_leaf("str"), "ps_unicode_name", span)


def _resource_search() -> str:
    import os
    import sys

    from pyscriptc.stdlib_queue import resource_root

    found: list[str] = []
    seen: set[str] = set()
    # The staged data-file root beside the emitted binary (issue #410) goes
    # first, so a dependency package's staged files win over any same-named
    # host package. Skipped when empty: a compile that stages nothing keeps
    # the host-only path exactly as before.
    staged = resource_root()
    if staged:
        found.append(staged)
        seen.add(staged)
    for entry in sys.path:
        if not entry:
            entry = os.getcwd()
        if not os.path.isdir(entry):
            continue
        path = os.path.abspath(entry)
        if path in seen:
            continue
        seen.add(path)
        found.append(path)
    return "\n".join(found)


def _as_file_value(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """as_file of a directory resource is that path. __enter__ returns it; __exit__ is a no-op."""

    if len(node.args) != 1 or node.keywords:
        lo.fail(node, "PS2003", "as_file expects 1 argument(s)")
    opened = lo._expr(node.args[0])
    if _node_type_kind(opened) != "class" or _type_name(_node_type(opened)) != "Path":
        lo.fail(node, "PS1003", "as_file takes a resource path")
    return opened


def _resource_files(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "importlib.resources.files expects 1 argument(s)")
    package = lo._expr(node.args[0])
    if _node_type_kind(package) != "str":
        lo.fail(node, "PS1003", "importlib.resources.files package is str")
    search = _const_text(_resource_search(), "str", span)
    return lo._abi_call(
        "importlib.resources",
        "files",
        [package, search],
        _class("Path"),
        "ps_res_files",
        span,
    )


def _atexit_register(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
        lo.fail(node, "PS2001", "atexit.register takes a no-argument function")
    name = node.args[0].id
    sig = lo.sigs.get(name)
    if sig is None:
        lo.fail(node, "PS2001", "atexit.register takes a no-argument function")
    params, _ret = sig
    if params:
        lo.fail(node, "PS2001", "atexit.register takes a no-argument function")
    target = _const_text(lo._ir_name(name), "str", span)
    return lo._abi_call("atexit", "register", [target], _t_leaf("none"), "", span)
