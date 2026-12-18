# SPDX-License-Identifier: Apache-2.0
"""FFI type vocabulary shared by manifest validation and lowering."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pyscriptc.errors import SpikeError
from pyscriptc.tacc import tacc, thas, tset


class FfiManifestError(SpikeError):
    """A manifest that does not validate. `code` is stable and testable."""

    def __init__(self, code: str, message: str, path: Path | None = None, where: str = "") -> None:
        location = ""
        if path is not None:
            location = f"{path}"
            if where:
                location = f"{location}: {where}"
        elif where:
            location = where
        super().__init__(code, f"{location}: {message}" if location else message)
        self.path = path
        self.where = where


def _split_optional(type_name: str) -> tuple[str, bool] | None:
    """The payload and the optional flag of a `T | None` spelling.

    The split walks the bracket depth: a `|` inside `dict[str, object]` is
    part of the type, not a union arm.
    """
    text = type_name.strip()
    depth = 0
    for index, char in enumerate(text):
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif char == "|" and depth == 0:
            rest = text[index + 1 :].strip()
            if rest == "None":
                return text[:index].strip(), True
            return None
    return None


def _split_params(raw: str) -> list[str]:
    """Split a parameter list on commas that are not inside brackets."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in raw:
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    tail = "".join(current)
    if tail.strip():
        parts.append(tail)
    return [part for part in parts if part.strip()]


def type_ir(type_name: str, handle_names: set[str] | None = None) -> dict[str, Any]:
    """The IR type dict for a manifest type name.

    The scalar names map onto the type dicts the lowerer already uses
    (`int` to `{"kind": "int"}`). A declared handle rides the `class` path,
    which the emitter lowers as a `ptr` (`.agents/docs/ffi/ffi-manifest.md`
    section 3). The caller passes the handle names so the mapping stays a
    pure function of the manifest.

    A handle type carries the `handle` marker so the lowerer can tell an
    opaque token from a user class: a handle has no fields and no
    arithmetic (issue #224).
    """
    names: set[str] = set()
    if handle_names is not None:
        names = handle_names
    name = type_name.strip()
    optional = _split_optional(name)
    if optional is not None:
        # `T | None` (issue #1343): the fetchone shape. The type dict keeps
        # the payload under `elem` with the `optional` mark; the lowerer
        # re-forms it into its own opt_ cell through `_opt_type`, which
        # owns the cell's declaration and layout.
        return {"optional": True, "elem": type_ir(optional[0], names)}
    if name in names:
        return handle_type(name)
    if name == "int":
        return {"kind": "int"}
    if name == "float":
        return {"kind": "float"}
    if name == "bool":
        return {"kind": "bool"}
    if name == "str":
        return {"kind": "str"}
    if name == "bytes":
        return {"kind": "bytes"}
    if name == "list":
        ir: dict[str, Any] = {"kind": "list"}
        tset(ir, "elem", {"kind": "none"})
        return ir
    if name == "dict":
        ir = {"kind": "dict"}
        tset(ir, "key", {"kind": "none"})
        tset(ir, "value", {"kind": "none"})
        return ir
    if name.startswith("list["):
        inner: str = name[5:-1].strip()
        ir = {"kind": "list"}
        tset(ir, "elem", type_ir(inner, names))
        return ir
    if name.startswith("dict["):
        pieces: list[str] = _split_params(name[5:-1].strip())
        ir = {"kind": "dict"}
        tset(ir, "key", type_ir(pieces[0].strip(), names))
        tset(ir, "value", type_ir(pieces[1].strip(), names))
        return ir
    if name == "None":
        return {"kind": "none"}
    if name == "object":
        # The tagged dynamic value (issue #1343): the same sum the `Any`
        # floor erases to (issue #1226), so a manifest parameter or return
        # can hold an int, a float, a str or None and the read site picks
        # the arm the tag names.
        return {"kind": "dynval"}
    raise FfiManifestError("PS4006", f"the type {name!r} has no IR type in the FFI vocabulary", None, "")


def handle_type(name: str) -> dict[str, Any]:
    """The IR type dict of a handle, with the `handle` marker set.

    The lowerer uses the marker to refuse field access and arithmetic on an
    opaque token, and to keep the handle out of the user-class machinery.
    """
    ir: dict[str, Any] = {"kind": "class"}
    tset(ir, "name", name)
    tset(ir, "handle", True)
    return ir


def is_handle_type(typ: dict[str, Any]) -> bool:
    """True when an IR type dict is an opaque manifest handle."""
    if not thas(typ, "kind") or not thas(typ, "handle"):
        return False
    kind: str = tacc(typ, "kind")
    handle: bool = tacc(typ, "handle")
    return kind == "class" and bool(handle)
