"""os and os.path call lowering.

The `os` and `posixpath` rows in `stdmore.REST_FIXED` cover the fixed-shape
calls. This module holds the ones whose arity or keyword set needs a
handler: `relpath` takes an optional `start`, and the `os.path` spellings
that take a `Path` need the string form.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import (
    _asg,
    _const_text,
    _field,
    _int,
    _nm,
    _node_type_kind,
    _t_leaf,
    _t_list,
)
from pyscriptc.tacc import tget, tset


def _relpath(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`posixpath.relpath(path, start=None)`.

    One argument uses the process cwd, two use the given start. The runtime
    takes both as strings, with an empty start meaning "cwd".
    """
    lo._reject_keywords(node)
    if len(node.args) not in {1, 2}:
        lo.fail(node, "PS2003", "posixpath.relpath expects 1 or 2 argument(s)")
    args = []
    for arg_node in node.args:
        arg = lo._expr(arg_node)
        if _node_type_kind(arg) != "str":
            lo.fail(node, "PS1003", "posixpath.relpath arguments are str")
        args.append(arg)
    if len(args) == 1:
        args.append(_const_text("", "str", span))
    return lo._abi_call("posixpath", "relpath", args, _t_leaf("str"), "ps_path_relpath", span)


def _commonpath(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`posixpath.commonpath(paths)`: the longest shared leading chain of
    components. The runtime raises CPython's ValueError for an empty
    sequence and for mixed absolute and relative paths.
    """
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "posixpath.commonpath expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    typ = tget(arg, "type", {})
    if _node_type_kind(arg) != "list" or tget(tget(typ, "elem", {}), "kind") != "str":
        lo.fail(node, "PS1003", "posixpath.commonpath takes a list of str")
    return lo._abi_call("posixpath", "commonpath", [arg], _t_leaf("str"), "ps_path_commonpath", span)


def _os_open(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`os.open(path, flags, mode=0o777)`: mode only matters with O_CREAT."""
    lo.mobile_guard(node, "os.open", "osfd")
    lo._reject_keywords(node)
    if len(node.args) not in {2, 3}:
        lo.fail(node, "PS2003", "os.open expects 2 or 3 argument(s)")
    args = []
    path = lo._expr(node.args[0])
    if _node_type_kind(path) != "str":
        lo.fail(node, "PS1003", "os.open takes a str path")
    args.append(path)
    for arg_node in node.args[1:]:
        arg = lo._expr(arg_node)
        if _node_type_kind(arg) != "int":
            lo.fail(node, "PS1003", "os.open flags and mode are int")
        args.append(arg)
    if len(args) == 2:
        args.append(_int(511, span))
    return lo._abi_call("os", "open", args, _t_leaf("int"), "ps_os_open", span)


def _walk(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`os.walk(top)` as a materialized list of the (dirpath, dirnames,
    filenames) triples (issue #509).

    The runtime pre-computes every row in CPython's topdown pre-order, so a
    loop body that edits `dirnames` does not prune the walk (divergence 47)
    and `topdown`, `onerror` and `followlinks` stay fenced. The result is a
    `list` of the synthetic 3-tuple class, so `for root, dirs, files in
    os.walk(top)` lowers through the same unpack the dict.items loop uses.
    """
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "os.walk expects 1 argument(s)")
    top = lo._expr(node.args[0])
    if _node_type_kind(top) != "str":
        lo.fail(node, "PS1003", "os.walk top is str")
    ls = _t_list(_t_leaf("str"))
    elem = lo._tuple_type([_t_leaf("str"), ls, ls], node)
    return lo._abi_call("os", "walk", [top], _t_list(elem), "ps_os_walk", span)


def _os_read(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`os.read(fd, n)`: n bytes into a fresh buffer."""
    lo.mobile_guard(node, "os.read", "osfd")
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.read expects 2 argument(s)")
    fd = lo._expr(node.args[0])
    size = lo._expr(node.args[1])
    for arg, what in ((fd, "fd"), (size, "size")):
        if _node_type_kind(arg) != "int":
            lo.fail(node, "PS1003", f"os.read {what} is int")
    return lo._abi_call("os", "read", [fd, size], _t_leaf("bytes"), "ps_os_read", span)


def _os_pipe(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`os.pipe()` returns the (read, write) pair as the synthetic tuple
    (issue #1245). The fds come back in CPython's order, read first. Like
    `mkstemp`, the caller owns both ends and closes them itself; the probe
    prints booleans (a fd number differs between runs)."""
    lo.mobile_guard(node, "os.pipe", "osfd")
    if node.keywords:
        lo.fail(node, "PS2003", "os.pipe lowers the 0-argument form only")
    if len(node.args) != 0:
        lo.fail(node, "PS2003", "os.pipe lowers the 0-argument form only")
    record = lo._tuple_type([_t_leaf("int"), _t_leaf("int")], node)
    call = lo._abi_call("os", "pipe", [], record, "ps_os_pipe", span)
    box = lo._temp("pipe")
    tset(lo.locals, box, record)
    lo.prelude.append(_asg(box, call, span))
    rec = _nm(box, record, span)
    read_fd = _field(rec, "_0", _t_leaf("int"), span)
    write_fd = _field(rec, "_1", _t_leaf("int"), span)
    return lo._materialize_tuple([read_fd, write_fd], span, node)


def _os_dup(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`os.dup(fd)`: a new descriptor for the same file."""
    lo.mobile_guard(node, "os.dup", "osfd")
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "os.dup expects 1 argument(s)")
    fd = lo._expr(node.args[0])
    if _node_type_kind(fd) != "int":
        lo.fail(node, "PS1003", "os.dup fd is int")
    return lo._abi_call("os", "dup", [fd], _t_leaf("int"), "ps_os_dup", span)


def _os_dup2(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`os.dup2(fd, fd2)`: fd2 becomes a copy of fd; the result is fd2."""
    lo.mobile_guard(node, "os.dup2", "osfd")
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "os.dup2 expects 2 argument(s)")
    fd = lo._expr(node.args[0])
    fd2 = lo._expr(node.args[1])
    for arg, what in ((fd, "fd"), (fd2, "fd2")):
        if _node_type_kind(arg) != "int":
            lo.fail(node, "PS1003", f"os.dup2 {what} is int")
    return lo._abi_call("os", "dup2", [fd, fd2], _t_leaf("int"), "ps_os_dup2", span)


def _split(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`posixpath.split(path)` as the (head, tail) tuple (issue #2267).

    CPython defines dirname/basename as split()[0]/split()[1], so the two
    scalar runtime calls answer the halves exactly; the tuple materializes
    in the lowering, matching the math.modf shape.
    """
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "posixpath.split expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    if _node_type_kind(arg) != "str":
        lo.fail(node, "PS1003", "posixpath.split path is str")
    head = lo._abi_call("posixpath", "split.first", [arg], _t_leaf("str"), "ps_path_dir", span)
    tail = lo._abi_call("posixpath", "split.second", [arg], _t_leaf("str"), "ps_path_base", span)
    return lo._materialize_tuple([head, tail], span, node)


def _split_family(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    """`posixpath.splitext`/`splitdrive`: the runtime answers each half as
    a scalar (issue #2267), the tuple materializes in the lowering."""
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", f"posixpath.{attr} expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    if _node_type_kind(arg) != "str":
        lo.fail(node, "PS1003", f"posixpath.{attr} path is str")
    first = lo._abi_call("posixpath", f"{attr}.first", [arg], _t_leaf("str"), f"ps_path_{attr}_first", span)
    second = lo._abi_call("posixpath", f"{attr}.second", [arg], _t_leaf("str"), f"ps_path_{attr}_second", span)
    return lo._materialize_tuple([first, second], span, node)


def _splitext(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    return _split_family(lo, node, span, "splitext")


def _splitdrive(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    return _split_family(lo, node, span, "splitdrive")
