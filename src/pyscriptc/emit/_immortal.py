# SPDX-License-Identifier: Apache-2.0
"""Compile-time immortal string-binding analysis shared by the LLVM lanes."""

from __future__ import annotations

from typing import Any

from pyscriptc.emit._ir import _items, _node_target, _opt_str, _type_of
from pyscriptc.tirserde import node_to_dict


def _plain_dict(value: Any) -> Any:
    if isinstance(value, dict):
        return value
    return node_to_dict(value)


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
    kinds: dict[str, str] = {}
    for local in _items(fn, "locals"):
        local_name: str = _opt_str(local, "name")
        local_type: dict[str, Any] = _type_of(local)
        local_kind: str = local_type["kind"]
        if local_name not in boxed and local_kind in {"str", "bytes"}:
            kinds[local_name] = local_kind
    if not kinds:
        return {}

    writes: dict[str, int] = {}
    constant: set[str] = set(kinds)
    facts: dict[str, tuple[int, int] | None] = {}

    def const_buffer_fact(expr: Any) -> tuple[bool, tuple[int, int] | None]:
        plain: Any = _plain_dict(expr)
        if not isinstance(plain, dict):
            return False, None
        typ: dict[str, Any] = _type_of(plain)
        if plain.get("kind") != "const" or typ["kind"] not in {"str", "bytes"}:
            return False, None
        if typ["kind"] == "bytes":
            return True, None
        text = str(plain.get("value", ""))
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
        plain: Any = value
        if not isinstance(plain, dict):
            if isinstance(plain, (str, int, float, bool)) or plain is None:
                continue
            plain = node_to_dict(plain)
            if not isinstance(plain, dict):
                continue
        kind = plain.get("kind")
        if kind == "assign":
            is_constant, fact = const_buffer_fact(plain.get("value"))
            note_write(_node_target(plain), is_constant, fact)
        elif kind in {"annassign", "augassign"}:
            note_write(_node_target(plain), False, None)
        else:
            target = plain.get("target")
            if kind in {"for", "with"} and isinstance(target, str):
                note_write(target, False, None)
        for child_key, child in plain.items():
            if child_key in {"target", "id"} and isinstance(child, str):
                continue
            if isinstance(child, (dict, list)) or hasattr(child, "kind"):
                stack.append(child)
    return {name: facts[name] for name in constant if writes.get(name) == 1}
