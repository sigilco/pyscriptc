"""Recursive repr spec for the lowered `print(container)` calls.

A `PsSeq` cell is only a byte size, so the element type has to ride the
`ps_seq_repr`/`ps_map_repr` abi call as text. The spec is a small prefix
string the runtime reprs in `ps_fmt.c` parse:

- `i` int, `f` float, `s` str, `b` bool, `y` bytes: the scalar leaves
- `l` + spec: a list cell (a `PsSeq *`)
- `t` + spec: a set cell (a `PsSeq *`, braces and the `set()` empty
  spelling)
- `d` + key char + spec: a dict cell (a `PsMap *`); the key char is `i`
  or `s`, matching the map's stored `key_kind`
- `o` + dict spec: an `OrderedDict` cell, `OrderedDict({...})` with the
  `OrderedDict()` empty spelling
- `D` + factory char + dict spec: a `defaultdict` cell,
  `defaultdict(<class 'list'>, {...})`; the factory char is `l` list,
  `t` set, `d` dict, `i` int, `f` float or `s` str, read off the value
  type the `defaultdict(factory)` lowering already checked against it
- `u` + count byte + per-field (len byte + spec): a synthetic `tuple_N`
  class cell (a pointer to the `%cls` struct). The field specs ride in
  field order; the runtime derives each field's struct offset from the
  field kind's size and alignment, the same layout LLVM gives the
  struct. Field and arity counts stay under 128 so every length rides
  one byte; a wider shape keeps the caller's PS2003 fence.

`type_spec` returns the spec for one type record, or None when the type
is outside the printable set (the caller keeps its PS2003 fence). The
`classes` table resolves a `tuple_N` class name to its field types; a
class that is not a synthetic tuple has no spec.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc._irnode import F_TMARK_DEFAULTDICT, F_TMARK_ORDERED, F_TMARK_VARTUPLE, F_TSET, T
from pyscriptc.tacc import tget
from pyscriptc.tirserde import dict_to_type

_SCALAR = {"int": "i", "float": "f", "str": "s", "bool": "b", "bytes": "y"}

# The largest arity or field-spec length the one-byte `u` framing carries.
_SPEC_BYTE_MAX = 127


def _dict_spec(typ: dict[str, Any], classes: dict[str, Any] | None) -> str | None:
    t = dict_to_type(typ)
    if not isinstance(t, T):
        return None
    return _spec(t, classes)


def _tuple_spec(info: dict[str, Any], classes: dict[str, Any] | None) -> str | None:
    """The `u` spec for one synthetic tuple class, or None when a field
    is outside the printable set."""

    fields = tget(info, "fields") or []
    if not fields or len(fields) > _SPEC_BYTE_MAX:
        return None
    parts: list[str] = []
    for field in fields:
        sub = _dict_spec(tget(field, "type"), classes)
        if sub is None or len(sub) > _SPEC_BYTE_MAX:
            return None
        parts.append(sub)
    out = "u" + chr(len(parts))
    for sub in parts:
        out += chr(len(sub)) + sub
    return out


def _factory_char(value: T) -> str | None:
    """The `D` factory char for a defaultdict value type, or None."""

    if value.kind == "list":
        return "t" if value.flags & F_TSET else "l"
    if value.kind == "dict":
        return "d"
    if value.kind in ("int", "float", "str"):
        return value.kind[0]
    return None


def _spec(t: T, classes: dict[str, Any] | None) -> str | None:
    kind = t.kind
    if kind in _SCALAR:
        return _SCALAR[kind]
    if kind == "list":
        if t.elem is None:
            return None
        inner = _spec(t.elem, classes)
        if inner is None:
            return None
        if t.flags & F_TMARK_VARTUPLE:
            return "p" + inner
        return ("t" if t.flags & F_TSET else "l") + inner
    if kind == "dict":
        if t.key is None or t.value is None:
            return None
        key: str = t.key.kind
        if key not in ("int", "str"):
            return None
        inner = _spec(t.value, classes)
        if inner is None:
            return None
        spec = "d" + ("i" if key == "int" else "s") + inner
        if t.flags & F_TMARK_DEFAULTDICT:
            factory = _factory_char(t.value)
            return None if factory is None else "D" + factory + spec
        if t.flags & F_TMARK_ORDERED:
            return "o" + spec
        return spec
    if kind == "class" and classes is not None:
        info = classes.get(t.name)
        if info is not None and tget(info, "tuple"):
            return _tuple_spec(info, classes)
    return None


def type_spec(typ: dict[str, Any], classes: dict[str, Any] | None = None) -> str | None:
    """The repr spec for `typ`, or None when it is not printable."""

    return _dict_spec(typ, classes)


def elementwise_repr_ast(iter_ast: ast.expr) -> ast.expr:
    """The comprehension spelling of a list repr over the given iterable
    expression: `"[" + ", ".join([repr(__elem) for __elem in <iter>]) + "]"`.

    A list whose elements carry no scalar spec - models, or nested lists
    of them - reprs elementwise in CPython, and the join is exactly the
    list repr: brackets, the elements' own reprs joined on ", ". The
    iterable expression sits inside the comprehension, so it evaluates
    once, in place, and `repr` of each element dispatches to the element
    type's own spelling - a model's dunder, or a nested list recursing
    through the same rewrite (issue #1895).
    """
    template = ast.parse('"[" + ", ".join([repr(__elem) for __elem in __iter]) + "]"', mode="eval").body
    comp = next(sub for sub in ast.walk(template) if isinstance(sub, ast.ListComp))
    comp.generators[0].iter = iter_ast
    return template


def elementwise_reprable(elem: dict, classes: dict) -> bool:
    """Whether a list element type reprs through the elementwise join.

    A user class element does: `repr` of the instance dispatches to the
    class's own written or generated dunder. The synthetic classes do not
    carry one (an optional box, a synthetic tuple, the regex Match), and
    an optional element's None arm has no lowering either, so those keep
    the caller's original fence. A nested list element always qualifies -
    its own elements are decided one level down, inside the rewrite.
    """
    if elem is None or isinstance(elem, (str, int, bool, list)):
        return False
    kind = tget(elem, "kind")
    if kind == "list":
        return not tget(elem, "set")
    if kind != "class":
        return False
    if tget(elem, "optional"):
        return False
    info = classes.get(tget(elem, "name"), {})
    return not tget(info, "synthetic")
