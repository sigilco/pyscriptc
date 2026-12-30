"""GENERATED from lowering/hashlib.toml by scripts/gen_lowering.py - do not edit.

hashlib call lowering: the streaming hash constructors
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.lower._core import _assign, _mk_span, _name
from pyscriptc.restlower._shared import _class, _const_int, _node_type_kind
from pyscriptc.tacc import tacc, tset
from pyscriptc.tirserde import dict_to_node


def _lower_md5(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.md5 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "md5",
            [_const_int(1, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.md5 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "md5",
        [_const_int(1, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha1(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha1 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha1",
            [_const_int(2, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha1 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha1",
        [_const_int(2, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha256(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha256 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha256",
            [_const_int(3, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha256 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha256",
        [_const_int(3, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha384(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha384 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha384",
            [_const_int(4, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha384 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha384",
        [_const_int(4, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha512(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha512 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha512",
            [_const_int(5, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha512 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha512",
        [_const_int(5, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_blake2b(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.blake2b expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "blake2b",
            [_const_int(6, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.blake2b argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "blake2b",
        [_const_int(6, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_blake2s(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.blake2s expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "blake2s",
            [_const_int(7, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.blake2s argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "blake2s",
        [_const_int(7, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha3_224(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha3_224 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha3_224",
            [_const_int(8, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha3_224 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha3_224",
        [_const_int(8, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha3_256(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha3_256 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha3_256",
            [_const_int(9, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha3_256 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha3_256",
        [_const_int(9, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha3_384(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha3_384 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha3_384",
            [_const_int(10, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha3_384 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha3_384",
        [_const_int(10, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _lower_sha3_512(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) > 1:
        lo.fail(node, "PS2003", "hashlib.sha3_512 expects 0 or 1 argument(s)")
    if not node.args:
        return lo._abi_call(
            "hashlib",
            "sha3_512",
            [_const_int(11, span)],
            _class("Hash"),
            "ps_hash_new",
            span,
        )
    data = lo._expr(node.args[0])
    if _node_type_kind(data) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "hashlib.sha3_512 argument is str or bytes")
    h_t = lo._temp("hash").replace(".", "_")
    d_t = lo._temp("hashd").replace(".", "_")
    tset(lo.locals, h_t, _class("Hash"))
    tset(lo.locals, d_t, tacc(data, "type"))
    new = lo._abi_call(
        "hashlib",
        "sha3_512",
        [_const_int(11, span)],
        _class("Hash"),
        "ps_hash_new",
        span,
    )
    lo.prelude.append(_assign(h_t, new, span))
    lo.prelude.append(_assign(d_t, data, span))
    update = lo._abi_call(
        "hashlib",
        "Hash.update",
        [_name(h_t, _class("Hash"), span), _name(d_t, tacc(data, "type"), span)],
        {"kind": "none"},
        "ps_hash_update",
        span,
    )
    lo.prelude.append(_ir.expr_stmt(dict_to_node(update), _mk_span(span)))
    return _name(h_t, _class("Hash"), span)


def _hashlib_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "md5":
        return _lower_md5(lo, node, span)
    elif attr == "sha1":
        return _lower_sha1(lo, node, span)
    elif attr == "sha256":
        return _lower_sha256(lo, node, span)
    elif attr == "sha384":
        return _lower_sha384(lo, node, span)
    elif attr == "sha512":
        return _lower_sha512(lo, node, span)
    elif attr == "blake2b":
        return _lower_blake2b(lo, node, span)
    elif attr == "blake2s":
        return _lower_blake2s(lo, node, span)
    elif attr == "sha3_224":
        return _lower_sha3_224(lo, node, span)
    elif attr == "sha3_256":
        return _lower_sha3_256(lo, node, span)
    elif attr == "sha3_384":
        return _lower_sha3_384(lo, node, span)
    elif attr == "sha3_512":
        return _lower_sha3_512(lo, node, span)
    lo.fail(node, "PS2001", f"hashlib.{attr} is not in the lowered subset of hashlib")
    raise AssertionError("unreachable")
