"""The typed-IR serializer: dict reconstruction and the typed hash entry points.

Two jobs:

- the dict reconstruction of the typed HIR records (`node_to_dict` and its
  inverse `dict_to_node`), the seam the lowerer still crosses while the
  typed-IR migration runs;
- the hash entry points. `hash_module_node` / `payload_bytes_node` delegate
  to `pyscriptc.tirhash`, which walks the typed records in schema field
  order and owns the canonicity rules (recorded decision #830, D2: the
  dict-shape rules and `canonical.py` are retired, the typed serializer is
  the one canonicity owner).

The dict-shaped streaming path (`Serializer`, `payload_bytes`,
`hash_module`) is gone with `canonical.py`: the TIR gate hashes the typed
records, and the dict tree is a reconstruction, not the canonicity contract.
"""

from __future__ import annotations

from typing import Any

from pyscriptc._irnode import (
    F_BARE,
    F_FROZEN,
    F_IDENTITY,
    F_NEGATED,
    F_RERAISE,
    F_SET,
    F_STAR,
    F_TMARK_COUNTER,
    F_TMARK_DEFAULTDICT,
    F_TMARK_HANDLE,
    F_TMARK_ISLAND,
    F_TMARK_ORDERED,
    F_TMARK_VARTUPLE,
    F_TOPT,
    F_TSET,
    P_BOOL,
    P_BYTES,
    P_FLOAT,
    P_INT,
    P_NONE,
    P_STR,
    EnvItem,
    Handler,
    IrNode,
    Pair,
    Span,
    Stub,
    T,
    ThreadMeta,
    assign,
    attr,
    binary,
    builtin,
    call,
    cast,
    class_callee,
    closure,
    compare,
    const_node,
    contains,
    dict_lit,
    excmake,
    expr_stmt,
    function_callee,
    if_stmt,
    list_lit,
    method_callee,
    module_callee,
    name_expr,
    raise_stmt,
    return_stmt,
    setattr_stmt,
    setitem_stmt,
    subscript,
    t_buffer,
    t_class,
    t_dict,
    t_exc,
    t_func,
    t_leaf,
    t_list,
    try_stmt,
    unary,
    value_callee,
    while_stmt,
)
from pyscriptc.tacc import tacc, tget, thas, tset

# json.dumps short escapes for the C0 controls it does not write as \uXXXX.
_SHORT_ESCAPES = {
    0x08: "\\b",
    0x09: "\\t",
    0x0A: "\\n",
    0x0C: "\\f",
    0x0D: "\\r",
}

_HEX = "0123456789abcdef"

# Shared empty parameter list: `T.params or _EMPTY_PARAMS` spells the
# fallback without an unannotated empty-list literal.
_EMPTY_PARAMS: list[T] = []


def write_json_str(write: Any, text: str) -> None:
    """A JSON string: UTF-8 with json's ensure_ascii=False escaping.

    The shared escape primitive of the dict serializer and the typed
    walker (`pyscriptc.tirhash`); both byte streams must spell strings
    identically.
    """
    write(b'"')
    start = 0
    for index, char in enumerate(text):
        code = ord(char)
        if code == 0x22:
            escape = '\\"'
        elif code == 0x5C:
            escape = "\\\\"
        elif code < 0x20:
            escape = _SHORT_ESCAPES.get(code)
            if escape is None:
                # json's \\u%04x form, lower case hex digits.
                escape = "\\u" + _HEX[code >> 12] + _HEX[(code >> 8) & 0xF] + _HEX[(code >> 4) & 0xF] + _HEX[code & 0xF]
        else:
            continue
        if start < index:
            write(text[start:index].encode("utf-8"))
        write(escape.encode("ascii"))
        start = index + 1
    if start < len(text):
        write(text[start:].encode("utf-8"))
    write(b'"')


# --- typed-node reconstruction ------------------------------------------
#
# `pyscriptc._irnode` carries the typed HIR (R3 slice one). The dataclass
# module cannot host the dict reconstruction itself: a dict value is
# strictly type-checked (`dict value is X, annotation says Y`), so no
# lowered annotation describes the heterogeneous serializer dict, and
# this module already speaks `Any`. One visitor per record shape; the
# output is the exact dict the lowerer builds today, key for key, so the
# typed walk and the dict tree carry the same information (the typed
# payload spells it in schema field order).

_ABSENT: Any = object()


def _nd_key(node: Any, key: str) -> Any:
    """One output key of a node, or _ABSENT when the key is not emitted."""
    kind = node.kind
    if key == "kind":
        return kind
    if key == "span":
        return (
            None
            if node.span is None
            else {
                "file": node.span.file,
                "line": node.span.line,
                "col": node.span.col,
                "endLine": node.span.endLine,
                "endCol": node.span.endCol,
            }
        )
    if key == "type":
        return _ABSENT if node.type is None else _type_dict(node.type)
    if key == "value":
        if kind == "const":
            return _const_value(node)
        return _ABSENT if node.value is None else node.value
    if key == "else":
        return _ABSENT if node.else_ is None else node.else_
    if key == "tuple":
        return _ABSENT if node.tuple_ == "" else node.tuple_
    if key == "negated":
        # The dict IR always spells negated on contains (ir.py validates it);
        # the bit's absence reads as False.
        return bool(node.flags & F_NEGATED)
    if key == "set":
        return True if node.flags & F_SET else _ABSENT
    if key == "identity":
        return True if node.flags & F_IDENTITY else _ABSENT
    if key == "reraise":
        return True if node.flags & F_RERAISE else _ABSENT
    if key == "bare":
        return True if node.flags & F_BARE else _ABSENT
    if key == "frozen":
        return True if node.flags & F_FROZEN else _ABSENT
    if key == "message":
        return None if node.message is None else node.message
    if key == "code":
        return _ABSENT if node.code == -1 else node.code
    if key == "format_kwnames":
        return _ABSENT if node.format_kwnames == -1 else node.format_kwnames
    if key == "format_style":
        return _ABSENT if node.format_style == "" else node.format_style
    if key == "target" and kind == "value":
        return _ABSENT if node.target_node is None else node.target_node
    if key == "target":
        return _ABSENT if node.target == "" else node.target
    if key in {"args", "elems", "then", "body", "orelse", "finalbody"}:
        return _ABSENT if getattr(node, key) is None else getattr(node, key)
    if key == "env":
        return _ABSENT if node.env is None else node.env
    if key == "pairs":
        return _ABSENT if node.pairs is None else node.pairs
    if key == "handlers":
        return _ABSENT if node.handlers is None else node.handlers
    if key in {"stub", "thread_stub"}:
        return _ABSENT if getattr(node, key) is None else getattr(node, key)
    if key == "thread":
        return _ABSENT if node.thread is None else node.thread
    if key == "cause":
        return _ABSENT if node.cause is None else node.cause
    if key == "payload":
        return _ABSENT if node.payload is None else node.payload
    if key == "container":
        return _ABSENT if node.object is None else node.object
    # setitem spells the container as node.object too.
    if (
        key == "cond"
        or key == "expr"
        or key == "object"
        or key == "callee"
        or key == "operand"
        or key == "left"
        or key == "right"
        or key == "hay"
        or key == "needle"
        or key == "index"
    ):
        child = getattr(node, key)
        return _ABSENT if child is None else child
    text = getattr(node, key)
    return _ABSENT if text == "" else text


def _const_value(node: Any) -> Any:
    """The JSON value the dict IR stores for this const payload."""
    if node.ptag == P_BOOL:
        return node.svalue == "true"
    if node.ptag == P_NONE:
        return None
    return node.svalue


def _type_dict(typ: T) -> dict[str, Any]:
    """The type dict a `T` record spells. Dict input passes through:
    hybrid trees carry already-flattened fragments during the migration."""
    if isinstance(typ, dict):
        return {key: node_to_dict(item) for key, item in typ.items()}
    out: dict[str, Any] = {"kind": typ.kind}
    if typ.kind == "class":
        tset(out, "name", typ.name)
        if typ.label != "":
            tset(out, "label", typ.label)
        if typ.elem is not None:
            tset(out, "elem", _type_dict(typ.elem))
        if typ.flags & F_TOPT:
            tset(out, "optional", True)
        if typ.flags & F_TMARK_HANDLE:
            tset(out, "handle", True)
        if typ.flags & F_TMARK_ISLAND:
            tset(out, "island", True)
        return out
    if typ.kind == "list":
        if typ.elem is not None:
            tset(out, "elem", _type_dict(typ.elem))
        if typ.flags & F_TSET:
            tset(out, "set", True)
        if typ.flags & F_TMARK_VARTUPLE:
            tset(out, "vartuple", True)
        return out
    if typ.kind == "buffer":
        if typ.elem is not None:
            tset(out, "elem", _type_dict(typ.elem))
        return out
    if typ.kind == "iter":
        if typ.elem is not None:
            tset(out, "elem", _type_dict(typ.elem))
        return out
    if typ.kind == "dict":
        if typ.key is not None:
            tset(out, "key", _type_dict(typ.key))
        if typ.value is not None:
            tset(out, "value", _type_dict(typ.value))
        if typ.flags & F_TMARK_COUNTER:
            tset(out, "counter", True)
        if typ.flags & F_TMARK_DEFAULTDICT:
            tset(out, "defaultdict", True)
        if typ.flags & F_TMARK_ORDERED:
            tset(out, "ordered", True)
        return out
    if typ.kind == "func":
        tset(out, "params", [_type_dict(param) for param in typ.params or _EMPTY_PARAMS])
        if typ.ret is not None:
            tset(out, "return", _type_dict(typ.ret))
    if typ.kind == "typevar" and typ.name != "":
        tset(out, "name", typ.name)
    if typ.kind == "exc" and typ.name != "":
        # The user exception class a bound `except C as e` carries (issue
        # #448): the emitter reads the custom fields off the record's
        # payload with that class's layout.
        tset(out, "name", typ.name)
    if typ.phantom != "":
        tset(out, "phantom", typ.phantom)
    return out


def _env_dict(item: Any) -> Any:
    if item.name != "":
        return {"name": item.name, "type": _type_dict(item.type)}
    return {"init": node_to_dict(item.init), "type": _type_dict(item.type)}


def _stub_dict(stub: Stub) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tset(out, "bound", [_type_dict(item) for item in stub.bound])
    tset(out, "params", [_type_dict(item) for item in stub.params])
    tset(out, "return", _type_dict(stub.ret))
    return out


def _thread_dict(meta: Any) -> Any:
    out: dict[str, Any] = {}
    if meta.daemon:
        tset(out, "daemon", meta.daemon)
    if meta.name != "":
        tset(out, "name", meta.name)
    if meta.closure is not None:
        tset(out, "closure", node_to_dict(meta.closure))
    if meta.result is not None:
        tset(out, "result", _type_dict(meta.result))
        tset(out, "size", meta.size)
    return out


def _handler_dict(handler: Any) -> Any:
    out: dict[str, Any] = {
        "exc": handler.exc,
        "body": [node_to_dict(item) for item in handler.body],
    }
    if handler.codes is not None:
        tset(out, "codes", handler.codes)
    if handler.flags & F_BARE:
        tset(out, "bare", True)
    if handler.flags & F_STAR:
        tset(out, "star", True)
    if handler.excslot != "":
        tset(out, "excslot", handler.excslot)
    if handler.bind != "":
        tset(out, "bind", handler.bind)
    return out


# Output keys per node kind, the exact insertion order the lowerer's dict
# literals use; the serializer sorts keys, so only presence and value are
# the contract.
_NODE_KEYS: dict[str, list[str]] = {
    "assign": ["kind", "target", "value", "span"],
    "attr": ["kind", "name", "type", "value", "span"],
    "binary": ["kind", "left", "op", "right", "type", "span"],
    "builtin": ["kind", "name"],
    "call": [
        "kind",
        "callee",
        "args",
        "type",
        "span",
        "symbol",
        "format_style",
        "format_kwnames",
        "identity",
        "thread",
    ],
    "cast": ["kind", "op", "value", "type", "span"],
    "class": ["kind", "name", "label"],
    "closure": ["kind", "name", "env", "type", "stub", "thread_stub", "span"],
    "compare": ["kind", "left", "op", "right", "type", "span"],
    "contains": ["kind", "hay", "needle", "negated", "type", "span"],
    "const": ["kind", "value", "type", "span"],
    "dict": ["kind", "pairs", "type", "span"],
    "excmake": ["kind", "exc", "code", "message", "payload", "type", "span"],
    "expr": ["kind", "expr", "span"],
    "function": ["kind", "name"],
    "if": ["kind", "cond", "then", "else", "span"],
    "list": ["kind", "elems", "set", "frozen", "type", "span"],
    "method": ["kind", "receiver", "name", "tuple"],
    "module": ["kind", "module", "name"],
    "name": ["kind", "id", "type", "span"],
    "pass": ["kind", "span"],
    "raise": ["kind", "exc", "code", "message", "reraise", "excslot", "cause", "payload", "span"],
    "return": ["kind", "value", "span"],
    "setattr": ["kind", "object", "name", "value", "span"],
    "setitem": ["kind", "container", "index", "value", "span"],
    "subscript": ["kind", "value", "index", "type", "span"],
    "try": ["kind", "body", "handlers", "orelse", "brk", "cont", "finalbody", "span"],
    "unary": ["kind", "operand", "op", "type", "span"],
    "value": ["kind", "target"],
    "while": ["kind", "cond", "body", "span"],
}


def node_to_dict(value: Any) -> Any:
    """The dict IR one typed value spells: nodes, records, lists, dicts.

    A plain dict/list/str/int/bool/None passes through; an `_irnode`
    record reconstructs its dict. Returns the exact dict the lowerer
    builds today, key for key.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {key: node_to_dict(item) for key, item in value.items()}
    if isinstance(value, list):
        return [node_to_dict(item) for item in value]
    kind = getattr(value, "kind", None)
    if kind is None and hasattr(value, "bound"):
        # Stub: the partial/thread shim spec (before T: a Stub also has params/ret).
        return _stub_dict(value)
    if (
        hasattr(value, "ret")
        and hasattr(value, "params")
        and not hasattr(value, "bound")
        and not hasattr(value, "span")
    ):
        # T: a type dict passed at the top level.
        return _type_dict(value)
    if kind is None and hasattr(value, "endLine") and hasattr(value, "endCol"):
        # Span: a source range splatted or copied on its own.
        return _span_dict(value)
    if kind is None and hasattr(value, "exc") and hasattr(value, "body") and hasattr(value, "codes"):
        # Handler: one try-handler record splatted or copied on its own.
        return _handler_dict(value)
    if kind is None and hasattr(value, "key") and hasattr(value, "value"):
        # Pair: one dict-literal entry.
        return {"key": node_to_dict(value.key), "value": node_to_dict(value.value)}
    if kind is None and hasattr(value, "type") and (hasattr(value, "init") or hasattr(value, "name")):
        # EnvItem: a closure env entry.
        return _env_dict(value)
    if (
        kind is None
        and hasattr(value, "result")
        and hasattr(value, "size")
        or (kind is None and hasattr(value, "daemon"))
    ):
        # ThreadMeta.
        return _thread_dict(value)
    if kind is None:
        raise TypeError(f"the canonical IR carries a {type(value).__name__}; json.dumps would refuse it")
    if kind in {"excmake", "try"} and hasattr(value, "body"):
        if kind == "excmake":
            out: dict[str, Any] = {"kind": kind, "exc": value.exc}
            if value.code != -1:
                tset(out, "code", value.code)
            tset(out, "message", None if value.message is None else node_to_dict(value.message))
            if value.payload is not None:
                tset(out, "payload", node_to_dict(value.payload))
            if value.type is not None:
                tset(out, "type", _type_dict(value.type))
            if value.span is not None:
                tset(out, "span", _span_dict(value.span))
            return out
        return _try_dict(value)
    if not hasattr(value, "span"):
        # A callee record (function/method/module/class/builtin/value) or
        # a handler/env/stub/thread record handled by its parent.
        return _callee_or_record(value)
    return _node_dict(value)


def _node_dict(node: Any) -> Any:
    out: dict[str, Any] = {}
    for key in _NODE_KEYS.get(node.kind, ()):
        val = _nd_key(node, key)
        if val is _ABSENT:
            continue
        tset(out, key, node_to_dict(val))
    if node.extra:
        for key, item in node.extra.items():
            tset(out, key, node_to_dict(item))
    return out


def _span_dict(span: Span) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tset(out, "file", span.file)
    tset(out, "line", span.line)
    tset(out, "col", span.col)
    tset(out, "endLine", span.endLine)
    tset(out, "endCol", span.endCol)
    return out


def _try_dict(node: Any) -> Any:
    out: dict[str, Any] = {
        "kind": "try",
        "body": [node_to_dict(item) for item in node.body or []],
        "handlers": [_handler_dict(handler) for handler in node.handlers or []],
    }
    if node.orelse is not None:
        tset(out, "orelse", [node_to_dict(item) for item in node.orelse])
        if node.brk != "":
            tset(out, "brk", node.brk)
        if node.cont != "":
            tset(out, "cont", node.cont)
    if node.finalbody is not None:
        tset(out, "finalbody", [node_to_dict(item) for item in node.finalbody])
    if node.span is not None:
        tset(out, "span", _span_dict(node.span))
    return out


def _callee_or_record(value: Any) -> Any:
    # Handler: exc list of names.
    if hasattr(value, "codes"):
        return _handler_dict(value)
    # EnvItem: init or name plus type.
    if hasattr(value, "init") or (hasattr(value, "name") and hasattr(value, "type") and not hasattr(value, "kind")):
        if value.name != "":
            return {"name": value.name, "type": _type_dict(value.type)}
        return {"init": node_to_dict(value.init), "type": _type_dict(value.type)}
    # Stub.
    if hasattr(value, "bound"):
        return _stub_dict(value)
    # ThreadMeta.
    if hasattr(value, "daemon") or (hasattr(value, "result") and hasattr(value, "size")):
        return _thread_dict(value)
    # Callee records: builtin / function / class / method / module / value.
    if hasattr(value, "receiver"):
        out: dict[str, Any] = {"kind": "method", "receiver": value.receiver, "name": value.name}
        if value.tuple_ != "":
            tset(out, "tuple", value.tuple_)
        return out
    if hasattr(value, "module"):
        return {"kind": "module", "module": value.module, "name": value.name}
    if hasattr(value, "target_node"):
        return {"kind": "value", "target": node_to_dict(value.target_node)}
    if value.kind == "excmake":
        out = {"kind": "excmake", "exc": value.exc}
        if value.code != -1:
            tset(out, "code", value.code)
        tset(out, "message", None if value.message is None else node_to_dict(value.message))
        if value.payload is not None:
            tset(out, "payload", node_to_dict(value.payload))
        if value.type is not None:
            tset(out, "type", _type_dict(value.type))
        if value.span is not None:
            tset(out, "span", _span_dict(value.span))
        return out
    out = {"kind": value.kind, "name": value.name}
    if value.label != "":
        tset(out, "label", value.label)
    return out


def payload_bytes_node(module: Any) -> bytes:
    """The canonical payload bytes of a typed-node module.

    The typed walker (`pyscriptc.tirhash`) emits the schema field order
    of each record, so the bytes are NOT the `sort_keys` bytes of the
    equivalent dict IR: field order replaces `sort_keys` as the
    canonicity mechanism (the typed-IR contract, ir-canonicity.md
    section 7). The trees agree; the key order is the schema order.
    """
    from pyscriptc.tirhash import payload_bytes_node as typed_payload

    return typed_payload(module)


def hash_module_node(module: Any) -> str:
    """SHA-256 hex of the canonical payload of a typed-node module.

    Hashed from the typed records in schema field order, without the
    `node_to_dict` reconstruction and without `canonicalize`: the typed
    serializer owns the path scrub, the class order, the handler `codes`
    order and the fence total order (recorded decision #830, P2).
    """
    from pyscriptc.tirhash import hash_module_node as typed_hash

    return typed_hash(module)


# --- dict-IR admission ---------------------------------------------------
#
# The reverse of `node_to_dict`: a dict-IR value the old lowerer produces
# becomes the typed record the R3 shapes carry. `_core.py` converts its
# node-construction helpers through this on the way in and through
# `node_to_dict` on the way out, so consumers still read the dict shape
# while the nodes are the thing being built.

_PTAGS = {"str": P_STR, "int": P_INT, "float": P_FLOAT, "bool": P_BOOL, "none": P_NONE, "bytes": P_BYTES}


class HybridType(dict):
    """A union-carrying type dict with the `T` record's attribute spelling.

    The typed record has no arm-list slot yet. Keeping the type a dict makes
    serialization lossless; the attribute views keep the migration-era
    consumers that read `.kind`, `.elem` or `.flags` working while the type
    tree is hybrid.
    """

    @property
    def kind(self) -> str:
        return str(self.get("kind", ""))

    @property
    def elem(self) -> Any:
        return dict_to_type(self.get("elem")) if self.get("elem") is not None else None

    @property
    def key(self) -> Any:
        return dict_to_type(self.get("key")) if self.get("key") is not None else None

    @property
    def value(self) -> Any:
        return dict_to_type(self.get("value")) if self.get("value") is not None else None

    @property
    def params(self) -> list[Any]:
        return [dict_to_type(item) for item in self.get("params") or []]

    @property
    def ret(self) -> Any:
        return dict_to_type(self.get("return")) if self.get("return") is not None else None

    @property
    def name(self) -> str:
        return str(self.get("name", ""))

    @property
    def label(self) -> str:
        return str(self.get("label", ""))

    @property
    def flags(self) -> int:
        flags = 0
        if self.get("optional"):
            flags |= F_TOPT
        if self.get("set"):
            flags |= F_TSET
        if self.get("vartuple"):
            flags |= F_TMARK_VARTUPLE
        if self.get("handle"):
            flags |= F_TMARK_HANDLE
        if self.get("island"):
            flags |= F_TMARK_ISLAND
        if self.get("counter"):
            flags |= F_TMARK_COUNTER
        if self.get("defaultdict"):
            flags |= F_TMARK_DEFAULTDICT
        if self.get("ordered"):
            flags |= F_TMARK_ORDERED
        return flags

    @property
    def arms(self) -> list[Any]:
        return [dict_to_type(item) for item in self.get("arms") or []]


def _type_carries_union(d: Any) -> bool:
    """Whether a type tree carries the mixed/scalar union record.

    `T` has no arm-list slot yet, so the enclosing type stays in its dict
    spelling through the hybrid tree; converting the shell would silently
    strip the arms that narrowing and emitter type equality need.
    """
    if not isinstance(d, dict):
        return False
    if tget(d, "union"):
        return True
    for key in ("elem", "key", "value", "return"):
        if _type_carries_union(tget(d, key)):
            return True
    for key in ("params", "arms", "tuple_template"):
        for item in tget(d, key) or []:
            if _type_carries_union(item):
                return True
    return False


def dict_to_type(d: Any) -> Any:
    """The `T` record one dict-IR type spells; plain values pass through."""
    if d is None or not isinstance(d, dict) or not thas(d, "kind"):
        return d
    if _type_carries_union(d):
        return HybridType(d)
    kind = tacc(d, "kind")
    if kind == "class":
        return t_class(
            tget(d, "name", ""),
            tget(d, "label", ""),
            dict_to_type(tget(d, "elem")),
            bool(tget(d, "optional")),
            bool(tget(d, "handle")),
            bool(tget(d, "island")),
        )
    if kind == "list":
        return t_list(dict_to_type(tget(d, "elem")), bool(tget(d, "set")), bool(tget(d, "vartuple")))
    if kind == "buffer":
        return t_buffer(dict_to_type(tget(d, "elem")))
    if kind == "dict":
        return t_dict(
            dict_to_type(tget(d, "key")),
            dict_to_type(tget(d, "value")),
            bool(tget(d, "counter")),
            bool(tget(d, "defaultdict")),
            bool(tget(d, "ordered")),
        )
    if kind == "func":
        return t_func([dict_to_type(param) for param in tget(d, "params", [])], dict_to_type(tget(d, "return")))
    if kind == "typevar" and tget(d, "name", "") != "":
        # The `{"kind": "typevar", "name": T}` placeholder: T carries the
        # name so `_subst_type` can resolve it at the call site.
        return T(kind=kind, elem=None, key=None, value=None, params=None, ret=None, name=tacc(d, "name"))
    if kind == "exc":
        return t_exc(tget(d, "name", ""))
    if kind == "iter":
        return T(kind="iter", elem=dict_to_type(tget(d, "elem")), key=None, value=None, params=None, ret=None)
    leaf = t_leaf(kind)
    phantom = tget(d, "phantom", "")
    if phantom != "":
        leaf.phantom = str(phantom)
    return leaf


def dict_to_span(d: Any) -> Any:
    """The `Span` record one dict-IR span spells; None passes through."""
    if d is None:
        return None
    return Span(tacc(d, "file"), tacc(d, "line"), tacc(d, "col"), tacc(d, "endLine"), tacc(d, "endCol"))


def _extra_keys(d: Any, kind: str) -> dict | None:
    """The keys the input dict carries beyond the kind's schema spelling:
    the out-of-schema metadata (island marshalling, print sep/end/file,
    reduce fn, json_flags) that rides the typed node's `extra` channel so
    the round trip is lossless."""
    known = set(_NODE_KEYS.get(kind, ()))
    rest = {key: value for key, value in d.items() if key not in known}
    return rest or None


def _attach_extra(node: Any, d: Any, kind: str) -> Any:
    if hasattr(node, "kind"):
        extra = _extra_keys(d, kind)
        if extra:
            node.extra = {key: dict_to_node(value) for key, value in extra.items()}
    return node


def dict_to_node(d: Any) -> Any:
    """The typed record one dict-IR value spells: nodes, records, lists, dicts.

    A plain scalar (str/int/float/bool/None) passes through; a dict with a
    `kind` tag becomes the IrNode or callee record the tag names. Returns
    what `node_to_dict` maps back exactly, so the pair is a round trip.
    """
    if d is None or isinstance(d, (str, int, float, bool)):
        return d
    if isinstance(d, list):
        return [dict_to_node(item) for item in d]
    if not isinstance(d, dict):
        return d
    kind = tget(d, "kind")
    if kind is None:
        # The record shapes: handler / env item / pair / stub / thread,
        # keyed by the fields only that record carries.
        if thas(d, "exc") and thas(d, "body"):
            flags = (F_BARE if tget(d, "bare") else 0) | (F_STAR if tget(d, "star") else 0)
            return Handler(
                tacc(d, "exc"),
                tget(d, "codes"),
                _node_list(tacc(d, "body")),
                tget(d, "excslot", ""),
                tget(d, "bind", ""),
                flags,
            )
        if thas(d, "init"):
            return EnvItem(dict_to_node(tacc(d, "init")), dict_to_type(tacc(d, "type")), "")
        if thas(d, "name") and thas(d, "type"):
            return EnvItem(None, dict_to_type(tacc(d, "type")), tacc(d, "name"))
        if thas(d, "bound"):
            return Stub(
                [dict_to_type(item) for item in tacc(d, "bound")],
                [dict_to_type(item) for item in tacc(d, "params")],
                dict_to_type(tacc(d, "return")),
            )
        if thas(d, "daemon") or thas(d, "closure") or (thas(d, "result") and thas(d, "size")):
            return ThreadMeta(
                dict_to_node(tget(d, "closure")),
                dict_to_type(tget(d, "result")),
                tget(d, "size", 0),
                tget(d, "name", ""),
                tget(d, "daemon", 0),
            )
        if thas(d, "key") and thas(d, "value"):
            return Pair(dict_to_node(tacc(d, "key")), dict_to_node(tacc(d, "value")))
        raise TypeError(f"a kindless dict is not dict IR: {sorted(d)}")
    if kind == "tuple-const":
        # A module tuple constant is a compile-time record shape the list and
        # dict literals carry until the emitter materializes it in place. Keep
        # the dict whole: it is not an expression record in the typed HIR.
        return d
    if tget(d, "kind") == "call" and not _CALL_KEYS.issuperset(d):
        # Some calls carry keys the typed call record has no slot for: the
        # island call's island_fn/island_npos/island_nkw, print's sep/end/file,
        # sys.exit's exitMessage, reduce's fn, json_flags. Keep the dict whole
        # so the round trip stays lossless (embed, print and exit regressions).
        return d
    span = dict_to_span(tget(d, "span"))
    typ = dict_to_type(tget(d, "type"))
    flags = 0
    if tget(d, "negated"):
        flags |= F_NEGATED
    if tget(d, "set"):
        flags |= F_SET
    if tget(d, "identity"):
        flags |= F_IDENTITY
    if tget(d, "reraise"):
        flags |= F_RERAISE
    if tget(d, "bare"):
        flags |= F_BARE
    if tget(d, "frozen"):
        flags |= F_FROZEN
    if kind == "const":
        payload = tacc(tacc(d, "type"), "kind")
        value = tacc(d, "value")
        if payload == "bool":
            return const_node(P_BOOL, "true" if value else "false", typ, span)
        if payload == "any":
            # The unresolved slot's stray-walk zero (see lower._core._zero):
            # an str payload under the `any` type, P_STR like the spelling.
            return const_node(P_STR, "" if value is None else str(value), typ, span)
        svalue = "" if payload == "none" else value
        return _attach_extra(const_node(_PTAGS[payload], svalue, typ, span), d, kind)
    if kind == "value":
        return value_callee(dict_to_node(tacc(d, "target")))
    if kind == "excmake":
        return _attach_extra(
            excmake(
                tacc(d, "exc"),
                span,
                tget(d, "code", -1),
                dict_to_node(tget(d, "message")),
                dict_to_type(tget(d, "type")),
                dict_to_node(tget(d, "payload")),
            ),
            d,
            kind,
        )
    if kind == "method":
        return method_callee(tacc(d, "receiver"), tacc(d, "name"), tget(d, "tuple", ""))
    if kind == "module":
        return module_callee(tacc(d, "module"), tacc(d, "name"))
    if kind == "class":
        return class_callee(tacc(d, "name"))
    if kind == "builtin":
        return builtin(tacc(d, "name"))
    if kind == "function":
        return function_callee(tacc(d, "name"))
    if kind == "closure":
        return closure(
            tacc(d, "name"),
            [dict_to_node(item) for item in tacc(d, "env")],
            typ,
            span,
            dict_to_node(tget(d, "stub")),
            dict_to_node(tget(d, "thread_stub")),
        )
    # The kinds the IrNode factories carry one for one.
    made = _NODE_BUILDERS.get(kind)
    if made is not None:
        return _attach_extra(made(d, span, typ, flags), d, kind)
    raise TypeError(f"a {kind!r} node has no dict_to_node mapping yet")


def _node_list(items: Any) -> Any:
    return None if items is None else [dict_to_node(item) for item in items]


def _b_assign(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return assign(tacc(d, "target"), dict_to_node(tacc(d, "value")), span)


def _b_attr(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return attr(tacc(d, "name"), typ, dict_to_node(tacc(d, "value")), span)


def _b_binary(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return binary(tacc(d, "op"), dict_to_node(tacc(d, "left")), dict_to_node(tacc(d, "right")), typ, span)


_CALL_KEYS = {
    "kind",
    "callee",
    "args",
    "type",
    "span",
    "symbol",
    "format_style",
    "format_kwnames",
    "identity",
    "thread",
}


def _b_call(d: Any, span: Any, typ: Any, flags: int) -> Any:
    thread = dict_to_node(tget(d, "thread"))
    return call(
        dict_to_node(tacc(d, "callee")),
        _node_list(tget(d, "args")),
        typ,
        span,
        tget(d, "symbol", ""),
        tget(d, "format_style", ""),
        tget(d, "format_kwnames", -1),
        thread,
        bool(flags & F_IDENTITY),
    )


def _b_cast(d: Any, span: Any, typ: Any, flags: int) -> Any:
    # Tolerate historical artifacts that omit the op key; a cast written
    # without one reads back as the empty spelling, so the round trip is lossless.
    return cast(tget(d, "op", ""), dict_to_node(tacc(d, "value")), typ, span)


def _b_compare(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return compare(tacc(d, "op"), dict_to_node(tacc(d, "left")), dict_to_node(tacc(d, "right")), typ, span)


def _b_contains(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return contains(dict_to_node(tacc(d, "hay")), dict_to_node(tacc(d, "needle")), typ, span, bool(flags & F_NEGATED))


def _b_dict(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return dict_lit([dict_to_node(pair) for pair in tacc(d, "pairs")], typ, span)


def _b_expr(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return expr_stmt(dict_to_node(tacc(d, "expr")), span)


def _b_if(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return if_stmt(dict_to_node(tacc(d, "cond")), _node_list(tacc(d, "then")), _node_list(tget(d, "else")), span)


def _b_list(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return list_lit(_node_list(tacc(d, "elems")), typ, span, bool(flags & F_FROZEN))


def _b_name(d: Any, span: Any, typ: Any, flags: int) -> Any:
    # The island peek handle (lower/_stdlib.py) spells a name node with a
    # `name` key and no `id`; accept it so the node builders never crash on
    # the compiler's own IR, and round trip it unchanged.
    return name_expr(tget(d, "id", tget(d, "name", "")), typ, span)


def _b_raise(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return raise_stmt(
        tacc(d, "exc"),
        span,
        tget(d, "code", -1),
        dict_to_node(tget(d, "message")),
        bool(flags & F_RERAISE),
        tget(d, "excslot", ""),
        dict_to_node(tget(d, "cause")),
        dict_to_node(tget(d, "payload")),
    )


def _b_return(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return return_stmt(dict_to_node(tget(d, "value")), span)


def _b_setattr(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return setattr_stmt(dict_to_node(tacc(d, "object")), tacc(d, "name"), dict_to_node(tacc(d, "value")), span)


def _b_setitem(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return setitem_stmt(
        dict_to_node(tacc(d, "container")), dict_to_node(tacc(d, "index")), dict_to_node(tacc(d, "value")), span
    )


def _b_subscript(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return subscript(dict_to_node(tacc(d, "value")), dict_to_node(tacc(d, "index")), typ, span)


def _b_try(d: Any, span: Any, typ: Any, flags: int) -> Any:
    orelse = _node_list(tget(d, "orelse"))
    return try_stmt(
        _node_list(tacc(d, "body")),
        [dict_to_node(item) for item in tacc(d, "handlers")],
        span,
        orelse,
        _node_list(tget(d, "finalbody")),
        tget(d, "brk", "") if orelse is not None else "",
        tget(d, "cont", "") if orelse is not None else "",
    )


def _b_unary(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return unary(tacc(d, "op"), dict_to_node(tacc(d, "operand")), typ, span)


def _b_pass(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return IrNode(
        kind="pass",
        span=span,
        type=None,
        value=None,
        object=None,
        callee=None,
        args=None,
        env=None,
        stub=None,
        thread_stub=None,
        thread=None,
        operand=None,
        left=None,
        right=None,
        hay=None,
        needle=None,
        elems=None,
        pairs=None,
        index=None,
        cond=None,
        then=None,
        else_=None,
        body=None,
        orelse=None,
        finalbody=None,
        handlers=None,
        expr=None,
        message=None,
        cause=None,
        target_node=None,
    )


def _b_while(d: Any, span: Any, typ: Any, flags: int) -> Any:
    return while_stmt(dict_to_node(tacc(d, "cond")), _node_list(tacc(d, "body")), span)


_NODE_BUILDERS: dict[str, Any] = {
    "assign": _b_assign,
    "attr": _b_attr,
    "binary": _b_binary,
    "call": _b_call,
    "cast": _b_cast,
    "compare": _b_compare,
    "contains": _b_contains,
    "dict": _b_dict,
    "expr": _b_expr,
    "if": _b_if,
    "list": _b_list,
    "name": _b_name,
    "pass": _b_pass,
    "raise": _b_raise,
    "return": _b_return,
    "setattr": _b_setattr,
    "setitem": _b_setitem,
    "subscript": _b_subscript,
    "try": _b_try,
    "unary": _b_unary,
    "while": _b_while,
}
