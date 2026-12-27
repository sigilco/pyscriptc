"""uuid attribute lowering.

The module-member calls are generated from `lowering/uuid.toml`. This file
keeps the one piece that is not call vocabulary: `.hex` on a lowered uuid
call result. That attribute is the canonical text without the dashes, which
is what CPython's `.hex` holds; the `.int`, `.urn` and `.bytes` forms stay
refused.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.tacc import tget


def uuid_hex_attr(lo: Any, obj: dict[str, Any], name: str, span: dict[str, Any]) -> dict[str, Any] | None:
    """`.hex` on a lowered uuid call result, or None for another attribute.

    The lowerer's attribute walk calls this before the plain-str refusal, so
    `uuid4().hex` reads the way CPython's does without claiming `str` has a
    `.hex`: the receiver must be a uuid call expression.
    """
    if name != "hex":
        return None
    callee = tget(obj, "callee") or {}
    if tget(callee, "module") != "uuid" or tget(callee, "name") not in {"uuid1", "uuid4", "uuid5", "UUID"}:
        return None
    return lo._abi_call("uuid", "hex", [obj], {"kind": "str"}, "ps_uuid_hex", span)
