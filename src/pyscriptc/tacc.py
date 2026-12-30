"""Typed-or-dict transparent IR access (R3 migration scaffolding).

One access layer for the migration's middle state: consumers written
against it read typed `_irnode` records and residual raw-dict nodes
interchangeably, in the exact spelling the dict IR carries. Every key
reads through the same absence rules `tirserde._nd_key` owns, so a
consumer converted to `tacc`/`thas` behaves identically on both tree
shapes and the boundary can flip without a consumer-side flag day.

When the trees are fully typed this module retires: each `tacc(x, "k")`
is the attribute read `_nd_key` already documents.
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
    F_TMARK_COUNTER,
    F_TMARK_DEFAULTDICT,
    F_TMARK_HANDLE,
    F_TMARK_ISLAND,
    F_TMARK_ORDERED,
    F_TMARK_VARTUPLE,
    F_TOPT,
    F_TSET,
    P_BOOL,
    P_NONE,
    EnvItem,
    Handler,
    IrNode,
    Pair,
    Span,
    Stub,
    T,
    ThreadMeta,
)

_ABSENT = object()

_TYPE_FLAG_KEYS = {
    "optional": F_TOPT,
    "set": F_TSET,
    "handle": F_TMARK_HANDLE,
    "island": F_TMARK_ISLAND,
    "counter": F_TMARK_COUNTER,
    "defaultdict": F_TMARK_DEFAULTDICT,
    "ordered": F_TMARK_ORDERED,
    "vartuple": F_TMARK_VARTUPLE,
}

_NODE_FLAG_KEYS = {
    "negated": F_NEGATED,
    "set": F_SET,
    "identity": F_IDENTITY,
    "reraise": F_RERAISE,
    "bare": F_BARE,
    "frozen": F_FROZEN,
}


def _const_value(node: Any) -> Any:
    """The JSON value the dict IR stores for this const payload."""
    if node.ptag == P_BOOL:
        return node.svalue == "true"
    if node.ptag == P_NONE:
        return None
    return node.svalue


def _type_key(typ: Any, key: str) -> Any:
    if key == "kind":
        return typ.kind
    if key == "elem":
        return typ.elem if typ.elem is not None else _ABSENT
    if key == "key":
        return typ.key if typ.key is not None else _ABSENT
    if key == "value":
        return typ.value if typ.value is not None else _ABSENT
    if key == "params":
        return typ.params if typ.params is not None else []
    if key == "return":
        return typ.ret if typ.ret is not None else _ABSENT
    if key == "name":
        if typ.kind == "class" or (typ.kind in {"typevar", "exc"} and typ.name != ""):
            return typ.name
        return _ABSENT
    if key == "label":
        return typ.label if typ.label != "" else _ABSENT
    if key == "phantom":
        return typ.phantom if typ.phantom != "" else _ABSENT
    bit = _TYPE_FLAG_KEYS.get(key)
    if bit is not None:
        return True if typ.flags & bit else _ABSENT
    return _ABSENT


_CHILD_KEYS = frozenset(
    (
        "args",
        "elems",
        "then",
        "body",
        "orelse",
        "finalbody",
        "env",
        "pairs",
        "handlers",
        "stub",
        "thread_stub",
        "thread",
        "cause",
        "payload",
        "cond",
        "expr",
        "object",
        "callee",
        "operand",
        "left",
        "right",
        "hay",
        "needle",
        "index",
        "target_node",
    )
)


def _node_key(node: Any, key: str) -> Any:
    """One dict-IR key of a typed node: the value, or _ABSENT.

    Mirrors `tirserde._nd_key`; kept local so the migration's consumers
    never import the serializer.
    """
    kind = node.kind
    if key == "kind":
        return kind
    if key == "span":
        return node.span if node.span is not None else _ABSENT
    if key == "type":
        return node.type if node.type is not None else _ABSENT
    if key == "value":
        if kind == "const":
            return _const_value(node)
        return node.value if node.value is not None else _ABSENT
    if key == "else":
        return node.else_ if node.else_ is not None else _ABSENT
    if key == "tuple":
        return node.tuple_ if node.tuple_ != "" else _ABSENT
    if key == "negated":
        # The dict IR always spells negated on contains.
        return bool(node.flags & F_NEGATED)
    bit = _NODE_FLAG_KEYS.get(key)
    if bit is not None and key != "negated":
        return True if node.flags & bit else _ABSENT
    if key == "message":
        return node.message  # None is a spelled value on raise/excmake.
    if key == "code":
        return node.code if node.code != -1 else _ABSENT
    if key == "format_kwnames":
        return node.format_kwnames if node.format_kwnames != -1 else _ABSENT
    if key == "format_style":
        return node.format_style if node.format_style != "" else _ABSENT
    if key == "target" and kind == "value":
        return node.target_node if node.target_node is not None else _ABSENT
    if key == "container":
        return node.object if node.object is not None else _ABSENT
    if key in _CHILD_KEYS:
        child = getattr(node, key, None)
        return child if child is not None else _ABSENT
    # out-of-schema keys ride the extra side channel
    if not hasattr(node, key) or key not in getattr(node, "__dataclass_fields__", {}):
        if node.extra is not None and key in node.extra:
            return node.extra[key]
        return _ABSENT
    # str / int scalars: absent at the empty spelling.
    text = getattr(node, key, "")
    if isinstance(text, str):
        return text if text != "" else _ABSENT
    return text


def _is_type_record(value: Any) -> bool:
    # `kind` discriminates the type record T from Stub, which likewise
    # carries params+ret but no span: the thread/partial shim spec is a
    # small record, not a type.
    return hasattr(value, "params") and hasattr(value, "ret") and hasattr(value, "kind") and not hasattr(value, "span")


def _small_record_key(node: Any, key: str) -> Any:
    """A key of a small record (Pair, EnvItem, Handler, Stub, ThreadMeta,
    Span): the field of the same name, with the flag-word spellings the
    dict IR carries on handlers."""
    if key in ("bare", "star") and hasattr(node, "flags"):
        bit = F_BARE if key == "bare" else 64  # F_STAR
        return True if node.flags & bit else _ABSENT
    if key == "codes" and hasattr(node, "codes"):
        # The with-open/io close handlers spell no "codes" key at all; the
        # try spelling carries the empty list. None marks the absence.
        return node.codes if node.codes is not None else _ABSENT
    if key == "return" and hasattr(node, "ret") and not hasattr(node, "kind"):
        # The Stub record spells the field `ret` where the dict IR carries
        # the key `return` (the same rename the func type record makes).
        return node.ret if node.ret is not None else _ABSENT
    val = getattr(node, key, _ABSENT)
    # The dict spelling omits empty str scalars and empty-string defaults.
    if isinstance(val, str) and val == "":
        return _ABSENT
    return val


def tacc(node: Any, key: str) -> Any:
    """`node[key]` in the dict-IR spelling, on typed records or raw dicts.

    Raises KeyError where the dict access would: a key the kind does not
    carry. Children come back typed, so chained access stays in this
    module.
    """
    cls = node.__class__
    if cls is IrNode:
        val = _node_key(node, key)
        if val is _ABSENT:
            raise KeyError(key)
        return val
    if cls is dict or isinstance(node, dict):
        return node[key]
    if isinstance(node, (list, tuple, str)):
        return node[key]
    if not hasattr(node, "__dataclass_fields__") and hasattr(node, "__getitem__") and not isinstance(node, type):
        return node[key]
    if _is_type_record(node):
        val = _type_key(node, key)
    elif not hasattr(node, "kind"):
        val = _small_record_key(node, key)
    else:
        val = _node_key(node, key)
    if val is _ABSENT:
        raise KeyError(key)
    return val


def tget(node: Any, key: str, default: Any = None) -> Any:
    """`node.get(key, default)` in the dict-IR spelling."""
    if node.__class__ is IrNode:
        val = _node_key(node, key)
        return default if val is _ABSENT else val
    if isinstance(node, (set, frozenset, list, tuple, str)):
        return default
    if isinstance(node, dict):
        return node.get(key, default)
    if not hasattr(node, "__dataclass_fields__") and hasattr(node, "__getitem__") and not isinstance(node, type):
        try:
            return node[key] if key in node else default
        except TypeError:
            return default
    if _is_type_record(node):
        val = _type_key(node, key)
    elif not hasattr(node, "kind"):
        val = _small_record_key(node, key)
    else:
        val = _node_key(node, key)
    return default if val is _ABSENT else val


def thas(node: Any, key: str) -> bool:
    """`key in node` in the dict-IR spelling."""
    if node.__class__ is IrNode:
        return _node_key(node, key) is not _ABSENT
    if isinstance(node, (set, frozenset, list, tuple, str)):
        # Not an IR record at all: the membership test is the plain one
        # (needed-declaration sets, name lists, substring probes).
        return key in node
    if isinstance(node, dict):
        return key in node
    if not hasattr(node, "__dataclass_fields__") and hasattr(node, "__contains__") and not isinstance(node, type):
        # mapping-like objects that are neither dicts nor records (os.environ, ChainMap)
        try:
            return key in node
        except TypeError:
            return False
    if _is_type_record(node):
        return _type_key(node, key) is not _ABSENT
    if not hasattr(node, "kind"):
        return _small_record_key(node, key) is not _ABSENT
    return _node_key(node, key) is not _ABSENT


def tisnode(value: Any) -> bool:
    """The walker test: a dict-IR node or a typed record (not a list/scalar)."""
    return isinstance(value, dict) or hasattr(value, "kind") or hasattr(value, "body") and hasattr(value, "exc")


# dataclass field name -> dict-IR key spelling exceptions
_FIELD_KEYS = {"else_": "else", "tuple_": "tuple"}


def titems(node: Any) -> Any:
    """(key, value) pairs of a node in the dict spelling, for structural
    walks. Dicts pass through; typed records yield their carried fields
    (None/empty spellings skipped, matching what the dict omits)."""
    if isinstance(node, dict):
        return list(node.items())
    out: list[tuple[str, Any]] = []
    try:
        pairs = node.__dict__.items()
    except AttributeError:
        pairs = [(fname, getattr(node, fname)) for fname in node.__dataclass_fields__]
    for fname, value in pairs:
        if fname.startswith("_") or value is None or value == "" or value == 0:
            continue
        if fname == "extra":
            # The side channel's keys spell inline in the dict IR: structural
            # walks see them flattened, exactly where the pre-migration
            # spelling carried them.
            for ekey, evalue in value.items():
                out.append((ekey, evalue))
            continue
        key = _FIELD_KEYS.get(fname, fname)
        out.append((key, value))
    return out


def tset(node: Any, key: str, value: Any) -> None:
    """Write ``node[key] = value`` across representations.

    Dicts store plainly. Typed records write the schema field of the
    same name (with the else/else_ and tuple/tuple_ spelling mapping)
    when the key is part of the schema; keys outside the schema raise,
    matching what the dict tree would have carried (the mutation sites
    that add out-of-schema metadata target raw-dict fragments, which
    stay dicts).
    """
    if isinstance(node, dict):
        node[key] = value
        return
    if isinstance(node, (list, tuple)):
        node[key] = value
        return
    field = _WRITE_FIELDS.get(key)
    if field is None:
        if hasattr(node, "__setitem__") and not hasattr(node, "__dataclass_fields__"):
            node[key] = value
            return
        if hasattr(node, "kind"):
            # Out-of-schema metadata rides the side channel.
            if node.extra is None:
                node.extra = {}
            node.extra[key] = value
            return
        raise KeyError(f"tset: {type(node).__name__} has no schema field {key!r}")
    setattr(node, field, value)


_WRITE_FIELDS: dict = {}


def _install_write_fields() -> None:
    from pyscriptc._irnode import IrNode, T

    names = set(IrNode.__dataclass_fields__) | set(T.__dataclass_fields__)
    for name in names:
        _WRITE_FIELDS.setdefault(name, name)
    _WRITE_FIELDS["else"] = "else_"
    _WRITE_FIELDS["tuple"] = "tuple_"


_install_write_fields()


def tmerge(node: Any, overrides: dict) -> Any:
    """``{**node, **overrides}`` across representations: the copy-with-
    overrides splash the lowerer uses for derived type records.

    Dicts merge plainly. Typed records round-trip through the serde
    (flatten, merge, retype) so flag-spelling keys like ``ordered`` land
    as bits and child conversions stay exact; the splash sites are cold
    paths, so the conversion cost is noise.
    """
    if isinstance(node, dict):
        out = dict(node)
        out.update(overrides)
        return out
    if hasattr(node, "__dataclass_fields__"):
        from pyscriptc.tirserde import dict_to_node, dict_to_type, node_to_dict

        flat = node_to_dict(node)
        flat.update(overrides)
        if hasattr(node, "params") and hasattr(node, "ret") and not hasattr(node, "span"):
            return dict_to_type(flat)
        return dict_to_node(flat)
    raise TypeError(f"tmerge: unsupported {type(node).__name__}")


def tupdate(node: Any, mapping: dict) -> None:
    """``node.update(mapping)`` across representations, key by key."""
    if not isinstance(mapping, dict) and hasattr(mapping, "kind"):
        from pyscriptc.tirserde import node_to_dict

        mapping = node_to_dict(mapping)
    for key, value in mapping.items():
        tset(node, key, value)


# --- dict-IR read compatibility -----------------------------------------
#
# The shim block lives here rather than in `_irnode.py` because the
# dynamic class mutation (`cls.__getitem__ = ...`) is CPython-side access
# glue that can never lower: `_irnode.py` carries the self-compile receipt
# (tests/test_irnode_import.py) and stays pure record definitions, while
# the access layer owns the read surface the dict IR spelled.

# --- dict-IR read compatibility -----------------------------------------


def _ir_getitem(self, key):
    """`node[key]` in the dict-IR spelling: the migration's typed records
    keep the read surface the dict IR carried, so consumers (and the
    introspecting test suites) written against `node["kind"]` chains read
    both tree shapes unchanged. Writes stay attribute-only."""
    return tacc(self, key)


def _ir_get(self, key, default=None):
    return tget(self, key, default)


def _ir_contains(self, key):
    return thas(self, key)


def _ir_keys(self):
    """The keys the dict-IR spelling carries, so `dict(node)` and `{**node}`
    keep working on typed records: the copy is shallow in the dict IR's own
    sense (children shared by reference, read through the same access
    layer)."""
    from pyscriptc.tirserde import node_to_dict

    return list(node_to_dict(self).keys())


def _ir_items(self):
    return [(key, self[key]) for key in self.keys()]


def _ir_values(self):
    return [self[key] for key in self.keys()]


for _cls in (IrNode, T, Span, Pair, EnvItem, Stub, ThreadMeta, Handler):
    _cls.__getitem__ = _ir_getitem
    _cls.get = _ir_get
    _cls.__contains__ = _ir_contains
    _cls.keys = _ir_keys
    _cls.items = _ir_items
    _cls.values = _ir_values
