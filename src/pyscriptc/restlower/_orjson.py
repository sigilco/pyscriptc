"""orjson call lowering for the pyscriptc-orjson pack.

`orjson.dumps(obj, option=...)` returns bytes: the pack writes the compact
JSON through the runtime's json writer and hands the buffer back as bytes,
with the option subset `orjson.OPT_SORT_KEYS` and `orjson.OPT_INDENT_2`
mapped onto the writer's flags. `orjson.loads(data)` reads a str or bytes
into the annotated type, so the shape rules are the json.loads ones.
Everything else in orjson (the `default` callable, the `OPT_*` flags outside
the subset, `orjson.Fragment`, `orjson.JSONDecodeError`) stays fenced.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._stdlib_shared import _mod_call
from pyscriptc.restlower._shared import _node_type, _node_type_kind, _t_leaf
from pyscriptc.tirserde import node_to_dict

# The option subset. The writer's flag word is a different layout (bit 0
# sort keys, bits 8-15 indent, bit 16 compact), so `_option` maps the orjson
# names onto it.


def _orjson_call(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    if attr == "dumps":
        return _dumps(lo, node, span)
    if attr == "loads":
        return _loads(lo, node, span, expect)
    lo.fail(node, "PS2001", f"orjson.{attr} is not in the lowered subset of orjson")
    raise AssertionError("unreachable")


def _dumps(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "orjson.dumps expects 1 argument(s)")
    flags = 0x10000  # orjson.dumps is compact, the writer's default is not
    flags |= 0x20000  # orjson writes the non-ASCII text raw, like the library
    for keyword in node.keywords:
        if keyword.arg == "option":
            flags |= _option(lo, node, keyword.value)
        elif keyword.arg == "default":
            lo.fail(node, "PS2003", "orjson.dumps default is not lowered")
        else:
            lo.fail(node, "PS2003", f"orjson.dumps keyword {keyword.arg} is not lowered")
    value = lo._expr(node.args[0])
    lo._json_plain_write_gate(node, _node_type(value), "orjson.dumps")
    lo._json_type(node, _node_type(value), "orjson.dumps", root=True)
    # json_flags is out-of-schema; the node stays dict-shaped (pin: do not unwrap)
    built = _mod_call("orjson", "dumps", [value], _t_leaf("bytes"), span)
    expr = node_to_dict(built)
    expr.update({"json_flags": flags})
    return expr


def _option(lo: Any, node: ast.Call, expr: ast.expr) -> int:
    """The `option=` argument: one or more orjson.OPT_* names, or-ed."""
    if isinstance(expr, ast.Attribute):
        if expr.attr == "OPT_SORT_KEYS":
            return 1
        if expr.attr == "OPT_INDENT_2":
            return 2 << 8
        lo.fail(node, "PS2003", f"orjson.dumps option {expr.attr} is not in the lowered subset")
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        return _option(lo, node, expr.left) | _option(lo, node, expr.right)
    lo.fail(node, "PS2003", "orjson.dumps option is an orjson.OPT_* name")
    raise AssertionError("unreachable")


def _loads(lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "orjson.loads expects 1 argument(s)")
    lo._reject_keywords(node)
    expect = lo._json_plain_expect(node, expect, "orjson.loads")
    lo._json_type(node, expect, "orjson.loads", root=True)
    arg = lo._expr(node.args[0])
    if _node_type_kind(arg) not in {"str", "bytes"}:
        lo.fail(node, "PS1003", "orjson.loads argument is " + repr(_node_type(arg)) + ", expected str or bytes")
    return _mod_call("orjson", "loads", [arg], expect, span)
