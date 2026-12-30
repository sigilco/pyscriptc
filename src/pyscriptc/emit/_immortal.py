# SPDX-License-Identifier: Apache-2.0
"""Compile-time immortal string-binding analysis shared by the LLVM lanes."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from pyscriptc.emit._ir import _items, _node_target, _opt_str, _type_of
from pyscriptc.tacc import tacc, thas


def _walkable(value: Any) -> bool:
    return isinstance(value, (dict, list)) or hasattr(value, "__dataclass_fields__")


def constant_str_binding_facts(fn: dict[str, Any], boxed: set[str]) -> dict[str, tuple[int, int] | None]:
    """Locals whose only write stores one compile-time immortal str/bytes constant.

    The value is the compile-time `(code-point count, ascii flag)` pair for a
    str constant, and None for bytes (bytes never carries a decoded count).

    This is deliberately narrower than the elision ladder: strings and bytes are
    immutable, the backing of a compile-time constant is the program-lifetime
    immortal object, and a boxed (closure-rebindable) local is excluded. Those
    three facts make the runtime retain/release pair a provable no-op for every
    read of the slot without changing copy-out or drop discipline generally.
    """
    param_names: set[str] = set()
    for param in _items(fn, "params"):
        param_names.add(_opt_str(param, "name"))
    kinds: dict[str, str] = {}
    for local in _items(fn, "locals"):
        local_name: str = _opt_str(local, "name")
        local_type: dict[str, Any] = _type_of(local)
        local_kind: str = local_type["kind"]
        if local_name not in boxed and local_name not in param_names and local_kind in {"str", "bytes"}:
            kinds[local_name] = local_kind
    if not kinds:
        return {}

    writes: dict[str, int] = {}
    constant: set[str] = set()
    for kind_name in kinds:
        constant.add(kind_name)
    facts: dict[str, tuple[int, int] | None] = {}

    def const_buffer_fact(expr: Any) -> tuple[bool, tuple[int, int] | None]:
        if not _walkable(expr) or isinstance(expr, list) or not thas(expr, "kind") or tacc(expr, "kind") != "const":
            return False, None
        typ: dict[str, Any] = _type_of(expr)
        if typ["kind"] not in {"str", "bytes"}:
            return False, None
        if typ["kind"] == "bytes":
            return True, None
        text = str(tacc(expr, "value"))
        return True, (len(text), 1 if text.isascii() else 0)

    def note_write(name: str, is_constant: bool, fact: tuple[int, int] | None) -> None:
        if name not in kinds:
            return
        writes[name] = writes.get(name, 0) + 1
        if not is_constant:
            constant.discard(name)
        else:
            facts[name] = fact

    stack: list[Any] = [_items(fn, "body")]
    while stack:
        value = stack.pop()
        if isinstance(value, list):
            stack.extend(value)
            continue
        if not _walkable(value):
            continue
        kind = tacc(value, "kind") if thas(value, "kind") else ""
        if kind == "assign":
            is_constant, fact = const_buffer_fact(tacc(value, "value"))
            note_write(_node_target(value), is_constant, fact)
        elif kind in {"annassign", "augassign"}:
            note_write(_node_target(value), False, None)
        else:
            if kind in {"for", "with"} and thas(value, "target"):
                target = tacc(value, "target")
                if isinstance(target, str):
                    note_write(target, False, None)
            if thas(value, "bind"):
                bind = tacc(value, "bind")
                if isinstance(bind, str):
                    note_write(bind, False, None)
        if isinstance(value, dict):
            for child_key, child in value.items():
                if child_key not in {"type", "span"} and _walkable(child):
                    stack.append(child)
        else:
            for field in fields(value):
                if field.name in {"type", "span"}:
                    continue
                child = getattr(value, field.name)
                if _walkable(child):
                    stack.append(child)
    return {name: facts[name] for name in constant if writes.get(name) == 1}
