"""hashlib method lowering and the unsupported-constructor fence.

The generated constructor rows answer the one-shot and streaming forms. The
streaming object whose `update(data)` folds bytes in and whose `digest()` and
`hexdigest()` read the result stays here (issue #1248).

Both forms return the same runtime record: a pointer to a `PsHash` context
(`ps_hash.c`). The one-shot call folds its argument into the context and
marks it done, so `hashlib.sha256(data).hexdigest()` reads the same digest
the one-shot call has always produced.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.restlower._shared import _node_type_kind, _t_leaf

# The algorithm ids the runtime numbers: 1 md5, 2 sha1, 3 sha256, 4 sha384,
# 5 sha512, 6 blake2b, 7 blake2s, 8-11 the sha3 family.
_ALGS: dict[str, int] = {
    "md5": 1,
    "sha1": 2,
    "sha256": 3,
    "sha384": 4,
    "sha512": 5,
    "blake2b": 6,
    "blake2s": 7,
    "sha3_224": 8,
    "sha3_256": 9,
    "sha3_384": 10,
    "sha3_512": 11,
}


def _hashlib_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    """The constructor fence left after the generated rows answer.

    The module handler still rejects keywords before the subset fence, the
    ordering the handwritten constructor dispatcher had.
    """
    lo._reject_keywords(node)
    lo.fail(node, "PS2001", f"hashlib.{attr} is not in the lowered subset of hashlib")
    raise AssertionError("unreachable")


def _hashlib_method(lo: Any, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
    """`h.update(data)`, `h.digest()` and `h.hexdigest()`.

    `update` returns None, like CPython. `digest` and `hexdigest` read the
    finalized digest; the runtime freezes it on the first read, so a second
    read returns the same bytes.
    """
    assert isinstance(node.func, ast.Attribute)
    lo._reject_keywords(node)
    attr = node.func.attr
    if attr == "update":
        if len(node.args) != 1:
            lo.fail(node, "PS2003", "Hash.update expects 1 argument(s)")
        data = lo._expr(node.args[0])
        if _node_type_kind(data) not in {"str", "bytes"}:
            lo.fail(node, "PS1003", "Hash.update argument is str or bytes")
        return lo._abi_call("hashlib", "Hash.update", [receiver, data], _t_leaf("none"), "ps_hash_update", span)
    if attr == "digest":
        if node.args:
            lo.fail(node, "PS2003", "Hash.digest expects 0 argument(s)")
        return lo._abi_call("hashlib", "Hash.digest", [receiver], _t_leaf("bytes"), "ps_hash_digest_ctx", span)
    if attr == "hexdigest":
        if node.args:
            lo.fail(node, "PS2003", "Hash.hexdigest expects 0 argument(s)")
        return lo._abi_call("hashlib", "Hash.hexdigest", [receiver], _t_leaf("str"), "ps_hash_hexdigest", span)
    lo.fail(node, "PS2001", f"Hash.{attr} is not lowered")
    raise AssertionError("unreachable")


def _hashlib_alg(lo: Any, node: ast.expr) -> int | None:
    """The algorithm id of a `hashlib.<alg>` spelling, for the hmac rows."""
    member = ""
    if isinstance(node, ast.Attribute):
        resolved = lo._resolve_module(node)
        if resolved is not None and resolved[1] == "hashlib":
            member = resolved[2]
    elif isinstance(node, ast.Name):
        binding = lo.bindings.get(node.id)
        if binding is not None and binding.kind == "func" and binding.module == "hashlib":
            member = binding.attr
    if not member:
        return None
    return _ALGS.get(member)


__all__ = ["_hashlib_alg", "_hashlib_call", "_hashlib_method"]
