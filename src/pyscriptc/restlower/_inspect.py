# `inspect.isawaitable` (issue #1819, the ×3-hit family of the hermes
# census): the question is answered statically because the subset types
# every value - a coroutine frame class answers True, every other
# concrete type answers False, and a genuinely dynamic value fences
# rather than guess. CPython's runtime isinstance walk is only needed
# for values the compiler cannot see, and those ride the island anyway.

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.reflection import inspect_note
from pyscriptc.restlower._shared import (
    _const_text,
    _node_type,
    _type_kind,
)
from pyscriptc.tacc import tacc, tget


def _inspect_call(lo: Any, node: ast.Call, span: dict[str, Any], expect: Any, attr: str) -> dict[str, Any]:
    if attr == "isawaitable":
        return _isawaitable_fold(lo, node, span)
    # The reflection members keep their family note when the module routes
    # through here: the note names the mechanism and the typed idiom, which
    # the generic subset message does not, and the coverage grouping reads
    # the family from the message text.
    note = inspect_note(attr)
    if note is not None:
        lo.fail(node, "PS2001", note)
    lo.fail(node, "PS2001", f"inspect.{attr} is not in the lowered subset of inspect")
    raise AssertionError("unreachable")


def _isawaitable_fold(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "inspect.isawaitable expects 1 argument")
    value = lo._expr(node.args[0])
    value_type = _node_type(value)
    kind = _type_kind(value_type)
    answer: bool | None = None
    if kind == "class" and not tget(value_type, "island") and not tget(value_type, "optional"):
        name = tacc(value_type, "name")
        if name.startswith(("coro.agen.", "coro.aiter.")):
            # An async generator is not awaitable in CPython.
            answer = False
        elif name.startswith("coro."):
            answer = True
        else:
            info = lo.classes.get(name) if hasattr(lo.classes, "get") else None
            methods = tacc(info, "methods") if info is not None else {}
            answer = "__await__" in methods
    elif kind in {"int", "str", "float", "bool", "bytes", "none", "list", "dict", "set", "tuple", "func", "range"}:
        answer = False
    if answer is None:
        lo.fail(node, "PS2001", "inspect.isawaitable of a dynamic or union value is not lowered")
    return _const_text("true" if answer else "false", "bool", span)
