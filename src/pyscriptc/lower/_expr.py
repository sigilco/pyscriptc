"""Expression lowering for the lowerer.

Split out of `__init__.py` as E0 move 2. `Lowerer` composes this mixin in.
The area owns the `_expr` dispatch and its expression-form methods: names,
constants, unary/binary, list and dict displays, subscripts and slices,
attributes, calls, `and`/`or`, conditionals, f-strings and `%` formatting.
The compare family (`_compare`, chains and membership, the optional equality
paths) and the node builders it spells with moved verbatim to
`lower._expr_compare`, which composes here as `ExprCompareMixin`.

Tables shared with the statement, call, and typing paths (`_CMP`, `_SCALAR`,
`_TRUTHY`, `_LIST_FORMS`, `_DICT_FORMS`, `_SET_FORMS`) live in `_core.py`;
`_INT_BIN`/`_FLOAT_BIN` are expression-only and stay here. The boundary calls
in both directions stay `self._method()` so the move is behavior-identical.
"""

from __future__ import annotations

import ast
import os
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc._rows_math import ROW_BINDABLE as MATH_ROW_BINDABLE
from pyscriptc.builtins import EXCEPTIONS
from pyscriptc.errors import span_of
from pyscriptc.ffitypes import type_ir
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import (
    _TRUTHY,
    _any_accepts,
    _any_contains,
    _assign,
    _attr,
    _binary_int,
    _compare,
    _concat_str,
    _const_bool,
    _const_int,
    _const_list_concat,
    _const_none,
    _const_str,
    _const_str_join,
    _name,
    _node_text,
    _op_text,
    _show,
    _static_int,
    _type_kind,
    _zero,
)
from pyscriptc.lower._expr_compare import (
    _NUMERIC,
    ExprCompareMixin,
    _assign_node,
    _attr_node,
    _cast_node,
    _compare_node,
    _contains_node,
    _expr_stmt_node,
    _if_node,
    _mk_span,
    _mk_type,
    _subscript_node,
    _unary_node,
    _while_node,
)
from pyscriptc.lower._ndarray import _dtype_of as _nd_dtype_of
from pyscriptc.lower._ndarray import _is_ndarray as _nd_is_ndarray
from pyscriptc.lower._ndarray import _ndarray_binary
from pyscriptc.reflection import inspect_note, typing_note
from pyscriptc.reprspec import elementwise_repr_ast, elementwise_reprable
from pyscriptc.restlower._argparse import path_attribute
from pyscriptc.restlower._shared import _const_text
from pyscriptc.sigrec import type_to_dict
from pyscriptc.stdlib_queue import (
    MATH_CONSTANTS,
    SPECIAL_FUNCTIONS,
    wave_function,
)
from pyscriptc.stdmore import class_constant, member_callable, module_constant
from pyscriptc.tacc import tacc, tget, thas, tmerge, tset
from pyscriptc.target import TARGET_VERSION_INFO
from pyscriptc.tirserde import dict_to_node

_INT_BIN = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.BitOr: "|",
    ast.BitAnd: "&",
    ast.BitXor: "^",
    ast.LShift: "<<",
    ast.RShift: ">>",
}
_FLOAT_BIN = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%", ast.FloorDiv: "//"}


def _is_empty_display(node: ast.expr) -> bool:
    """True for an expression that proves no type of its own.

    An empty list, dict or set display types from its context alone, so it
    needs the sibling arm's type (or an annotation) to lower. A non-empty
    display carries its own element type and never needs the rescue.
    """

    if isinstance(node, ast.List):
        return not node.elts
    if isinstance(node, ast.Dict):
        return not node.keys
    if isinstance(node, ast.Set):
        return not node.elts
    return False


def _const_node(value: Any, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The const node one dict-IR const spells."""
    # The direct dict shape: the typed round-trip emits the value and the
    # type unchanged for every leaf kind, so the machinery is per-literal
    # cost with no product - hundreds of thousands of constructions in the
    # bulk-literal tables (issue #1922).
    return {"kind": "const", "value": value, "type": typ, "span": span}


_PTAGS = {"str": _ir.P_STR, "int": _ir.P_INT, "float": _ir.P_FLOAT, "bytes": _ir.P_BYTES}


def _const_of(value: Any, kind: str, span: dict[str, Any]) -> dict[str, Any]:
    """The const node with the leaf type `kind` spells."""
    return _const_node(value, {"kind": kind}, span)


def _binary_node(
    op: str, left: dict[str, Any], right: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The binary operation node."""
    return _ir.binary(op, dict_to_node(left), dict_to_node(right), _mk_type(typ), _mk_span(span))


def _call_node(
    callee: dict[str, Any],
    args: list[dict[str, Any]],
    typ: dict[str, Any],
    span: dict[str, Any],
    *,
    format_style: str = "",
) -> dict[str, Any]:
    """The call node one dict-IR call spells."""
    return _ir.call(
        dict_to_node(callee),
        [dict_to_node(arg) for arg in args],
        _mk_type(typ),
        _mk_span(span),
        "",
        format_style,
        -1,
    )


def _builtin_call(name: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The call to a builtin."""
    return _call_node({"kind": "builtin", "name": name}, args, typ, span)


def _class_call(name: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The call to a class constructor."""
    return _call_node({"kind": "class", "name": name}, args, typ, span)


def _value_call(
    target: dict[str, Any], args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The indirect call through a callable value."""
    return _call_node({"kind": "value", "target": target}, args, typ, span)


def _closure_node(name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The closure node with the empty environment."""
    return _ir.closure(name, [], _mk_type(typ), _mk_span(span))


def _setattr_node(obj: dict[str, Any], name: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The attribute write node."""
    return _ir.setattr_stmt(dict_to_node(obj), name, dict_to_node(value), _mk_span(span))


def _setitem_node(
    container: dict[str, Any], index: dict[str, Any], value: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The container store node."""
    return _ir.setitem_stmt(dict_to_node(container), dict_to_node(index), dict_to_node(value), _mk_span(span))


def _name_node(name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The local read node."""
    return _ir.name_expr(name, _mk_type(typ), _mk_span(span))


def _list_node(elems: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The list display node."""
    # The direct dict shape: the elements embed unchanged either way, so the
    # typed round-trip is per-element cost with no product - the dominant
    # construction of the bulk-literal tables (issue #1922).
    return {"kind": "list", "elems": elems, "type": typ, "span": span}


def _dict_node(pairs: list[Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The dict display node; a pair is the `{"key": .., "value": ..}` dict."""
    return _ir.dict_lit(
        [_ir.Pair(dict_to_node(tacc(pair, "key")), dict_to_node(tacc(pair, "value"))) for pair in pairs],
        _mk_type(typ),
        _mk_span(span),
    )


def _raise_node(exc: str, span: dict[str, Any]) -> dict[str, Any]:
    """The bare raise node with no message."""
    return _ir.raise_stmt(exc, _mk_span(span), -1)


def _percent_conversions(fmt: dict[str, Any]) -> list[str] | None:
    """The conversion letters of a constant percent format string, in the
    order the arguments are consumed, or None when the format is not a
    constant or carries a shape the positional reading does not cover (a
    `%(name)` mapping key, a `*` width). `%%` consumes no argument.
    """

    if tget(fmt, "kind") != "const" or not isinstance(tget(fmt, "value"), str):
        return None
    text = tacc(fmt, "value")
    out: list[str] = []
    index = 0
    size = len(text)
    while index < size:
        if text[index] != "%":
            index += 1
            continue
        index += 1
        if index >= size:
            return None
        if text[index] == "%":
            index += 1
            continue
        if text[index] == "(":
            return None
        while index < size and text[index] in "#0- +":
            index += 1
        if index < size and text[index] == "*":
            return None
        while index < size and text[index].isdigit():
            index += 1
        if index < size and text[index] == ".":
            index += 1
            if index < size and text[index] == "*":
                return None
            while index < size and text[index].isdigit():
                index += 1
        while index < size and text[index] in "hlL":
            index += 1
        if index >= size:
            return None
        out.append(text[index])
        index += 1
    return out


class ExprMixin(ExprCompareMixin):
    def _expr(self, node: ast.expr, expect: dict[str, Any] | None = None) -> dict[str, Any]:
        value = self._expr_any(node, expect)
        # boxed:begin
        if expect is not None and not tget(expect, "island") and tget(tacc(value, "type"), "island"):
            return self._island_unmarshal(value, expect, span_of(node, self.filename), node)
        # boxed:end
        conversion_expect = tacc(expect, "elem") if expect is not None and tget(expect, "optional") else expect
        if conversion_expect is not None and self._dyn_container_conversion(tacc(value, "type"), conversion_expect):
            # A concrete scalar container crossing into an Any-valued
            # container parameter needs the dynamic element layout, not just
            # the outer container type. Copy it through the same runtime
            # conversion the dynamic-sum box uses; identity and later
            # mutation sharing are the copy-box seam of divergence 115.
            value_type = tacc(value, "type")
            if _type_kind(conversion_expect) == "list":
                value = self._dyn_copy_container(
                    value, _type_kind(tacc(value_type, "elem")), "seq", conversion_expect, span_of(node, self.filename)
                )
            else:
                value = self._dyn_copy_container(
                    value, _type_kind(tacc(value_type, "value")), "map", conversion_expect, span_of(node, self.filename)
                )
        if expect is not None and tget(expect, "optional") and not tget(tacc(value, "type"), "optional"):
            # `T | None` takes a bare T or None by boxing it: heap value with a
            # `_tag` flag and a `_val` field, allocated zeroed (tag false).
            elem = tacc(expect, "elem")
            if tacc(tacc(value, "type"), "kind") == "none" or (
                types_equal(tacc(value, "type"), elem)
                or self._accepts_protocol(elem, tacc(value, "type"))
                or self._accepts_nominal(elem, tacc(value, "type"))
                or (_type_kind(elem) == "int" and _type_kind(tacc(value, "type")) == "bool")
            ):
                return self._opt_box(
                    None if tacc(tacc(value, "type"), "kind") == "none" else value, expect, span_of(node, self.filename)
                )
            if tget(elem, "union") and not tget(tacc(value, "type"), "union"):
                # An optional discriminated union takes an arm through both
                # boxes: first the union cell, then the outer present/empty
                # optional cell.
                index = self._union_arm_index(elem, tacc(value, "type"))
                if index is not None:
                    span = span_of(node, self.filename)
                    return self._opt_box(self._union_box(value, elem, index, span), expect, span)
        if expect is not None and tget(expect, "union") and not tget(tacc(value, "type"), "union"):
            # Discriminated unions (issue #1677): an arm value boxes into the
            # tagged sum - `_tag` is the arm index, `_val` the payload. The
            # payload store retypes to the field's first-arm spelling because
            # the representation is uniform (every arm is a pointer).
            index = self._union_arm_index(expect, tacc(value, "type"))
            if index is not None:
                return self._union_box(value, expect, index, span_of(node, self.filename))
        if expect is not None and _type_kind(expect) == "dynval" and _type_kind(tacc(value, "type")) != "dynval":
            # The tagged dynamic value (issue #1226) takes any lowered value
            # by boxing it: a heap cell whose tag names the arm and whose
            # payload carries the value. A None boxes as the None arm.
            return self._dyn_box(value, span_of(node, self.filename), node)
        if expect is not None:
            return self._dyn_checked_read(value, expect, span_of(node, self.filename))
        return value

    def _dyn_box(self, value: dict[str, Any], span: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        """Box `value` into a dynamic value's heap cell (issue #1226).

        The cell is one `ps_dyn_new_*` call per arm; the tag rides the cell
        and the payload sits at a fixed offset. A `dynval` passes through
        unboxed. The runtime helpers marshal like every other runtime call
        (an int rides i64, a str its (len, ptr) pair, a heap kind its
        pointer), so the argument carries its own static type. `bytes` is
        not an arm of the sum (the JSON codec has no bytes), so it keeps
        its PS2002 fence through the regular path.
        """
        typ = _ir.t_leaf("dynval")
        kind = _type_kind(tacc(value, "type"))
        symbol = {
            "none": "ps_dyn_new_none",
            "bool": "ps_dyn_new_bool",
            "int": "ps_dyn_new_int",
            "float": "ps_dyn_new_float",
            "str": "ps_dyn_new_str",
            "list": "ps_dyn_new_list",
            "dict": "ps_dyn_new_dict",
        }.get(kind)
        if symbol is None:
            self.fail(node, "PS2002", f"{kind} is not an arm of the dynamic value sum (issue #1226)")
        if kind == "list" and _type_kind(tget(tacc(value, "type"), "elem", {})) != "dynval":
            # Zero-copy is only sound when the elements already are dynval
            # cells: the dynamic list arm expects that layout, and a concrete
            # list stores raw values at the same offsets, so element access
            # through the cell would read garbage. Scalar and str elements
            # copy-box through the runtime (issue #1611); a nested concrete
            # container stays fenced.
            elem_kind = _type_kind(tget(tacc(value, "type"), "elem", {}))
            if elem_kind not in {"bool", "int", "float", "str"}:
                self.fail(node, "PS2002", f"a list of {elem_kind} cannot box into the dynamic value sum (issue #1611)")
            return self._dyn_copybox(value, elem_kind, "seq", typ, span)
        if kind == "dict":
            if _type_kind(tget(tacc(value, "type"), "key", {})) != "str":
                # The dynamic map's keys ride the str layout; an int-keyed map
                # stores them raw, so the walk would read garbage.
                self.fail(node, "PS2002", "a non-str-keyed dict cannot box into the dynamic value sum (issue #1611)")
            if _type_kind(tget(tacc(value, "type"), "value", {})) != "dynval":
                val_kind = _type_kind(tget(tacc(value, "type"), "value", {}))
                if val_kind not in {"bool", "int", "float", "str"}:
                    self.fail(
                        node, "PS2002", f"a dict of {val_kind} cannot box into the dynamic value sum (issue #1611)"
                    )
                return self._dyn_copybox(value, val_kind, "map", typ, span)
        args = [] if kind == "none" else [value]
        if kind == "none" and tacc(value, "kind") != "const":
            # A None-returning call still has its effects. The none arm's
            # constructor takes no payload, so sequence that evaluation
            # before the box instead of dropping it with the value slot.
            self.prelude.append(_expr_stmt_node(value, span))
        return self._abi_call("builtins", "dyn.new", args, typ, symbol, span)

    def _dyn_container_conversion(self, value_type: dict[str, Any], expect: dict[str, Any]) -> bool:
        """True when a concrete container must copy into an Any element layout."""
        if _type_kind(value_type) != _type_kind(expect):
            return False
        kind = _type_kind(expect)
        if kind == "list":
            return (
                not tget(value_type, "set")
                and not tget(expect, "set")
                and _type_kind(tacc(expect, "elem")) == "dynval"
                and _type_kind(tacc(value_type, "elem")) in {"bool", "int", "float", "str"}
            )
        if kind == "dict":
            return (
                types_equal(tacc(value_type, "key"), tacc(expect, "key"))
                and _type_kind(tacc(expect, "value")) == "dynval"
                and _type_kind(tacc(value_type, "value")) in {"bool", "int", "float", "str"}
            )
        return False

    def _dyn_copy_container(
        self, value: dict[str, Any], elem_kind: str, shape: str, typ: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        """Copy one concrete scalar container into dynamic-element layout."""
        tag = {"bool": 1, "int": 2, "float": 3, "str": 4}[elem_kind]
        stride = {"bool": 1, "int": 8, "float": 8, "str": 16}[elem_kind]
        if shape == "seq":
            return self._abi_call(
                "builtins",
                "dyn.copyseq",
                [value, _const_int(tag, span), _const_int(stride, span)],
                typ,
                "ps_dyn_copy_seq",
                span,
            )
        return self._abi_call(
            "builtins",
            "dyn.copymap",
            [value, _const_int(tag, span), _const_int(stride, span)],
            typ,
            "ps_dyn_copy_map",
            span,
        )

    def _dyn_copybox(
        self, value: dict[str, Any], elem_kind: str, shape: str, typ: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        """Copy-box a concrete scalar container into the dynamic sum (issue #1611).

        The runtime walks the concrete layout at the static stride and builds
        a new container of dynval cells, one per element, then the ordinary
        constructor boxes the copy. The strides are the emitter's slot sizes:
        one byte for a bool, eight for an int or float, the 16-byte (len,
        data) prefix for a str. Nested concrete containers stay fenced, so
        the element kind is always a scalar or str here.
        """
        if shape == "seq":
            inner_typ: dict[str, Any] = {"kind": "list", "elem": {"kind": "dynval"}}
            copied = self._dyn_copy_container(value, elem_kind, shape, inner_typ, span)
            return self._abi_call("builtins", "dyn.new", [copied], typ, "ps_dyn_new_list", span)
        inner_typ = {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "dynval"}}
        copied = self._dyn_copy_container(value, elem_kind, shape, inner_typ, span)
        return self._abi_call("builtins", "dyn.new", [copied], typ, "ps_dyn_new_dict", span)

    def _dyn_project(self, name: str, arm: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """The narrowed read of a dynamic value (issue #1280): one runtime
        call per arm, the payload projected off the cell the `isinstance`
        tag test already proved. The cell rides the argument as its own
        `dynval` type; the call's result type is the arm's."""
        kind: str = tacc(arm, "kind")
        symbol = {
            "bool": "ps_dyn_bool",
            "int": "ps_dyn_int",
            "float": "ps_dyn_float",
            "str": "ps_dyn_get_str",
            "list": "ps_dyn_list",
            "dict": "ps_dyn_dict",
        }[kind]
        cell = _name(name, self.locals[name], span)
        if kind == "str":
            # The str projection fills the four-field header (the cell
            # carries only the 16-byte prefix), so the result type is str.
            return self._abi_call("builtins", "dyn.get", [cell], {"kind": "str"}, symbol, span)
        return self._abi_call("builtins", "dyn.get", [cell], arm, symbol, span)

    def _dyn_checked_read(self, value: dict[str, Any], arm: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Project a dynamic container element at a typed read site.

        `Any` inside a container is the tagged dynamic representation: the
        write boxes and the concrete read has to prove the arm before the
        payload load. The typed read site is the proof spelling the old
        unresolved-`any` slot used (`v: int = d[k]`, or a concrete call
        parameter), but the proof is now a runtime tag test rather than a
        representationless reinterpretation. A wrong payload raises
        TypeError instead of reading one arm as another.
        """
        if _type_kind(tacc(value, "type")) != "dynval" or tget(arm, "optional") or tget(arm, "union"):
            return value
        kind = _type_kind(arm)
        tag = {"bool": 1, "int": 2, "float": 3, "str": 4, "list": 5, "dict": 6}.get(kind)
        if tag is None:
            return value
        if kind == "list" and _type_kind(tacc(arm, "elem")) != "dynval":
            # The cell's list arm stores dynamic element pointers; projecting
            # it as a concrete-element list would reinterpret every slot.
            return value
        if kind == "dict" and _type_kind(tacc(arm, "value")) != "dynval":
            return value
        temp = self._temp("dynread")
        dyn_t = {"kind": "dynval"}
        tset(self.locals, temp, dyn_t)
        self.prelude.append(_assign(temp, value, span))
        cell = _name(temp, dyn_t, span)
        hit = self._abi_call("builtins", "dyn.is", [cell], {"kind": "bool"}, f"ps_dyn_is:{tag}", span)
        miss = _ir.unary("not", dict_to_node(hit), _ir.t_leaf("bool"), _mk_span(span))
        message = _const_str(f"dynamic value is not {kind}", span)
        raised = _ir.raise_stmt("TypeError", _mk_span(span), -1, dict_to_node(message))
        self.prelude.append(_ir.if_stmt(miss, [dict_to_node(raised)], [], _mk_span(span)))
        return self._dyn_project(temp, arm, span)

    def _union_arm_index(self, union: dict[str, Any], value_type: dict[str, Any]) -> int | None:
        """The arm index a value type boxes into, or None when it is no arm.

        Exact arms win first, so `True` in `int | bool` boxes as bool. Only
        when no exact arm exists does the nominal-subclass rule look for a
        base-class arm; the order-insensitive canonical arm order keeps that
        choice deterministic.
        """
        arms = tget(union, "arms") or []
        for index, arm in enumerate(arms):
            if types_equal(value_type, arm):
                return index
        for index, arm in enumerate(arms):
            if self._isinstance_holds(value_type, arm) or self._accepts_protocol(arm, value_type):
                return index
        return None

    def _union_box(
        self, value: dict[str, Any], typ: dict[str, Any], index: int, span: dict[str, Any]
    ) -> dict[str, Any]:
        if _type_kind(typ) == "union":
            return self._tagged_union_box(value, typ, index, span)
        return self._class_union_box(value, typ, index, span)

    def _tagged_union_box(
        self, value: dict[str, Any], typ: dict[str, Any], index: int, span: dict[str, Any]
    ) -> dict[str, Any]:
        """Box one arm value into the mixed/scalar union cell.

        The runtime is deliberately representation-only: the compiler supplies
        the arm index and the static argument type supplies the payload
        marshalling. Heap objects cross as their original pointer, so object
        identity and exact container parameter types survive narrowing.
        """
        kind = _type_kind(tacc(value, "type"))
        symbol = {
            "none": "ps_union_new_none",
            "bool": "ps_union_new_bool",
            "int": "ps_union_new_int",
            "float": "ps_union_new_float",
            "str": "ps_union_new_str",
            "bytes": "ps_union_new_bytes",
        }.get(kind, "ps_union_new_ptr")
        return self._abi_call(
            "builtins",
            "union.new",
            [_const_int(index, span), value],
            typ,
            symbol,
            span,
        )

    def _tagged_union_project(self, value: dict[str, Any], arm: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Project the payload of a mixed/scalar union after a narrowing proof."""
        kind = _type_kind(arm)
        symbol = {
            "bool": "ps_union_bool",
            "int": "ps_union_int",
            "float": "ps_union_float",
            "str": "ps_union_get_buf",
            "bytes": "ps_union_get_buf",
        }.get(kind, "ps_union_ptr")
        return self._abi_call("builtins", "union.get", [value], arm, symbol, span)

    def _union_dispatch_statements(
        self,
        value: dict[str, Any],
        result: str,
        span: dict[str, Any],
        callback: Any,
    ) -> list[dict[str, Any]]:
        """Statements assigning one per-arm expression to `result`.

        The receiver evaluates once into a pinned cell inside the returned
        statement list. Each arm callback runs with the exactly typed
        projection; prelude statements the callback generates are captured
        into that arm's branch rather than hoisted outside the dispatch, so a
        never-taken arm neither evaluates nor projects its payload.
        """
        typ = tacc(value, "type")
        arms = tget(typ, "arms") or []
        pin = self._temp("uniondispatch")
        tset(self.locals, pin, typ)

        def chain(index: int) -> list[dict[str, Any]]:
            arm = arms[index]
            projected = self._tagged_union_project(_name_node(pin, typ, span), arm, span)
            saved = self.prelude
            self.prelude = []
            try:
                produced = callback(projected, arm)
            finally:
                inner = self.prelude
                self.prelude = saved
            branch = [*inner, _assign_node(result, produced, span)]
            if index == len(arms) - 1:
                return branch
            pinned = _name_node(pin, typ, span)
            test = self._abi_call(
                "builtins", "union.is", [pinned, _const_int(index, span)], {"kind": "bool"}, "ps_union_is", span
            )
            return [_if_node(test, branch, chain(index + 1), span)]

        return [_assign_node(pin, value, span), *chain(0)]

    def _union_str_statements(
        self, value: dict[str, Any], result: str, node: ast.AST, span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Statements assigning the `str()` form of a union to `result."""

        def text(projected: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
            if _type_kind(arm) in {"int", "float", "bool", "bytes"}:
                return _builtin_call("str", [projected], {"kind": "str"}, span)
            return self._as_str(projected, node)

        return self._union_dispatch_statements(value, result, span, text)

    def _union_str(self, value: dict[str, Any], node: ast.AST, span: dict[str, Any]) -> dict[str, Any]:
        """The `str()` form of a mixed/scalar union, dispatched on its tag.

        Each arm projects the original payload and runs the ordinary str
        conversion for that exact static type, so scalar spellings, container
        reprs and user `__str__` definitions keep their existing semantics
        instead of a parallel union-specific formatter.
        """
        result = self._temp("unionstrout")
        tset(self.locals, result, {"kind": "str"})
        self.prelude.append(_assign_node(result, _const_str("", span), span))
        self.prelude.extend(self._union_str_statements(value, result, node, span))
        return _name_node(result, {"kind": "str"}, span)

    def _class_union_box(
        self, value: dict[str, Any], typ: dict[str, Any], index: int, span: dict[str, Any]
    ) -> dict[str, Any]:
        """Box `value` into the tagged-union heap cell (issue #1677).

        The cell is the synthetic class the union annotation declared:
        `_tag` carries the arm index, `_val` the payload pointer. The store
        retypes the payload to the field's spelling because every arm is a
        pointer - the layout never depends on which arm wrote it.
        """
        field_type = tacc(tacc(self.classes[tacc(typ, "name")], "fields")[1], "type")
        dest = self._temp("union")
        tset(self.locals, dest, typ)
        made = _class_call(tacc(typ, "name"), [], typ, span)
        self.prelude.append(_assign_node(dest, made, span))
        box = _name_node(dest, typ, span)
        self.prelude.append(_setattr_node(box, "_tag", _const_int(index, span), span))
        self.prelude.append(_setattr_node(box, "_val", tmerge(value, {"type": field_type}), span))
        return box

    def _opt_box(self, value: dict[str, Any] | None, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Box `value` into the `opt_*` heap cell, or emit the tagged-empty one.

        The cell is calloc'd, so `_tag` starts false (None); a wrapped value
        flips the tag and stores `_val`.
        """
        if value is not None and tacc(tacc(value, "type"), "kind") == "none":
            value = None
        dest = self._temp("opt")
        tset(self.locals, dest, typ)
        made = _class_call(tacc(typ, "name"), [], typ, span)
        self.prelude.append(_assign_node(dest, made, span))
        box = _name_node(dest, typ, span)
        if value is not None:
            self.prelude.append(_setattr_node(box, "_tag", _const_of(True, "bool", span), span))
            self.prelude.append(_setattr_node(_name_node(dest, typ, span), "_val", value, span))
        return box

    def _opt_truthy(self, expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Truthiness of a tagged optional: tagged and its value truthy.

        Heap elements are truthy whenever they exist, so the tag alone decides.
        """
        typ = tacc(expr, "type")
        tag = _attr_node(expr, "_tag", {"kind": "bool"}, span)
        if tacc(tacc(typ, "elem"), "kind") in {"class", "exc"}:
            return tag
        val = _attr_node(expr, "_val", tacc(typ, "elem"), span)
        res = self._temp("optcond")
        tset(self.locals, res, {"kind": "bool"})
        self.prelude.append(_assign_node(res, tag, span))
        retag = _attr_node(expr, "_tag", {"kind": "bool"}, span)
        saved = self.prelude
        self.prelude = []
        try:
            inner = self._truthy(val, span)
        finally:
            inner_pre = self.prelude
            self.prelude = saved
        # The empty optional has no `_val` payload at all. Every projection
        # or dispatch the truth test needs belongs inside the present branch;
        # hoisting even one statement reads the absent cell (the optional
        # scalar-union segfault shape).
        self.prelude.append(_if_node(retag, [*inner_pre, _assign_node(res, inner, span)], [], span))
        return _name_node(res, {"kind": "bool"}, span)

    def _expr_any(self, node: ast.expr, expect: dict[str, Any] | None = None) -> dict[str, Any]:
        span = span_of(node, self.filename)
        if expect is None and self.inf_peek:
            # The inference peek has no annotation to read an expected type
            # from. An unannotated empty display is ambiguous, never a
            # guess: the peek refuses it and the site keeps its fence with
            # the hint. A non-empty display lowers without an expectation
            # and its element type is the answer.
            expect = self.peek_infer
            self.peek_infer = None
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            return self._name(node, span)
        if isinstance(node, ast.Constant):
            return self._const(node, span)
        if isinstance(node, ast.UnaryOp):
            return self._unary(node, span)
        if isinstance(node, ast.BinOp):
            return self._binary(node, span)
        if isinstance(node, ast.Compare):
            return self._compare(node, span)
        if isinstance(node, ast.Call):
            return self._call(node, span, expect)
        if isinstance(node, ast.Attribute):
            return self._attribute(node, span, expect)
        if isinstance(node, ast.List):
            return self._list(node, span, expect)
        if isinstance(node, ast.Set):
            return self._set_display(node, span, expect)
        if isinstance(node, ast.Dict):
            return self._dict(node, span, expect)
        if isinstance(node, ast.Tuple):
            return self._tuple_expr(node, span, expect)
        if isinstance(node, ast.Subscript):
            return self._subscript(node, span, expect)
        if isinstance(node, ast.BoolOp):
            return self._boolop(node, span, expect=expect)
        if isinstance(node, ast.JoinedStr):
            return self._joined(node, span)
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            # Eager model: generator expressions materialize into a list at
            # the point of evaluation, like the iterator builtins do.
            return self._comp(node, span, expect)
        if isinstance(node, ast.IfExp):
            return self._ifexp(node, span, expect)
        if isinstance(node, ast.Lambda):
            return self._lambda(node, span, expect)
        if isinstance(node, ast.NamedExpr):
            return self._walrus(node, span)
        self.fail(node, "PS2002", f"{_node_text(node)} is not lowered")
        raise AssertionError("unreachable")

    def _walrus(self, node: ast.NamedExpr, span: dict[str, Any]) -> dict[str, Any]:
        """The walrus binding (issue: language-feature parity): the value
        lowers once, the store rides the current prelude so short-circuit
        and branch control flow sequence it exactly where the expression
        evaluates, and the expression's own value is the readback of the
        fresh binding - a duplicated value node would run a call's effects
        twice. The binding rules mirror a plain assignment target: a fresh
        name takes the value's type, a rebind must type-match. The target
        is a bare Name by syntax; comprehension-scope leakage is a no-op
        here because comprehensions lower eagerly inside the same frame."""
        name = node.target.id
        value = self._expr(node.value)
        typ = tacc(value, "type")
        existing = self.locals.get(name)
        if existing is None:
            tset(self.locals, name, typ)
        elif (
            not types_equal(existing, typ)
            and not self._accepts_protocol(existing, typ)
            and not self._accepts_nominal(existing, typ)
        ):
            self.fail(node, "PS1003", f"{name} is {_show(existing)}, and the walrus value is {_show(typ)}")
        self.prelude.append(_assign(name, value, span))
        return _name_node(name, self.locals[name], span)

    def _name(self, node: ast.Name, span: dict[str, Any]) -> dict[str, Any]:
        if node.id in self.dead_names:
            # `except E as e` deletes e at handler end (CPython's `del e`).
            # CPython raises NameError there; the subset fences instead.
            self.fail(node, "PS2002", f"{node.id} is deleted by the except handler that bound it")
        if node.id in self.consumed_handles:
            # A consuming call already took this handle: the value is a dead
            # pointer, and reading it would use a freed handle (#224).
            self.fail(
                node,
                "PS4010",
                f"{node.id} was consumed by an ffi call and is dead; open the resource again or use the "
                "handle the consuming call returned",
            )
        if node.id in self.locals:
            narrowed = self.opt_unwrap.get(node.id)
            if narrowed is not None:
                # Inside `if x is not None:` a read of x is its tagged value.
                elem = tacc(narrowed, "elem")
                value = _attr_node(_name(node.id, narrowed, span), "_val", elem, span)
                uarm = self.union_narrow.get(node.id)
                if uarm is not None and tget(elem, "union"):
                    # An optional union composes both proofs: first the
                    # optional payload, then the union arm payload.
                    if _type_kind(elem) == "union":
                        return self._tagged_union_project(value, uarm, span)
                    return _attr_node(value, "_val", uarm, span)
                return value
            arm = self.dyn_narrow.get(node.id)
            if arm is not None:
                # Inside `if isinstance(x, T):` a read of x is the arm's
                # payload, projected off the same cell (issue #1280).
                return self._dyn_project(node.id, arm, span)
            uarm = self.union_narrow.get(node.id)
            if uarm is not None:
                source = _name(node.id, self.locals[node.id], span)
                if _type_kind(self.locals[node.id]) == "union":
                    return self._tagged_union_project(source, uarm, span)
                # Inside `if isinstance(x, Cat):` on a class union a read of x
                # is the `_val` payload typed as the arm (issue #1677).
                return _attr_node(source, "_val", uarm, span)
            return _name(node.id, self.locals[node.id], span)
        if node.id == "cls" and self.cls_class is not None:
            # A classmethod body's `cls` is the compile-time class id
            # (issue #447, divergence 10): a plain int constant.
            return _const_int(self._class_ids.of(self.cls_class), span)
        if node.id in self.captures:
            return _name(node.id, self.captures[node.id], span)
        slot = self.global_slots.get(node.id)
        if slot is not None and tget(slot, "active"):
            return self._global_get(node.id, span)
        if node.id in self.constants:
            return self._reify_module_constant(self.constants[node.id], span)
        if node.id == "__name__":
            return _const_of(self.module_name or "__main__", "str", span)
        if node.id in self.type_aliases:
            note = typing_note(node.id)
            if note is not None:
                self.fail(node, "PS2002", note)
            self.fail(node, "PS2002", f"{node.id} is a typing name and is not a value")
        if node.id in self.typevars:
            self.fail(node, "PS2002", f"{node.id} is a TypeVar and is not a value")
        if node.id in self.newtypes:
            self.fail(node, "PS2002", f"{node.id} is a NewType and is not a value")
        binding = self.bindings.get(node.id)
        if binding is not None:
            if binding.queued:
                self._queued(node, f"{binding.module}.{binding.attr}" if binding.attr else binding.module)
            if binding.kind == "erased":
                note = typing_note(node.id)
                if note is not None:
                    self.fail(node, "PS2002", note)
                self.fail(node, "PS2002", f"{node.id} is a typing name and is not a value")
            if binding.kind == "handle":
                # A handle name is a type, not a value: `Conn` in an
                # annotation is the handle type; as a value it is opaque.
                self.fail(node, "PS4014", f"{node.id} is a handle type, not a value")
            if binding.kind == "const":
                manifest = self._ffi_module(binding.module)
                if manifest is not None:
                    found_const = manifest.const(binding.attr)
                    if found_const is None:
                        self.fail(node, "PS2001", f"{binding.module}.{binding.attr} is not a constant")
                    return _const_node(
                        found_const.value,
                        type_ir(found_const.type, manifest.handle_names),
                        span,
                    )
                if binding.module == "math":
                    value: Any = MATH_CONSTANTS[binding.attr]
                    typ: dict[str, Any] = {"kind": "float"}
                else:
                    found = module_constant(binding.module, binding.attr)
                    if found is None:
                        class_const = class_constant(binding.module, binding.attr)
                        if class_const is not None:
                            ctyp, symbol = class_const
                            return self._abi_call(binding.module, binding.attr, [], type_to_dict(ctyp), symbol, span)
                        self.fail(node, "PS2001", f"{binding.module}.{binding.attr} is not a constant")
                    value, typ = found
                return _const_node(value, typ, span)
            if binding.kind in {"module", "pkg", "island", "island_member"}:
                self.fail(node, "PS2002", f"module {node.id} is not a value in the static subset")
            self.fail(node, "PS2002", f"{node.id} is a function and is not a value")
        # boxed:begin
        # An island class taken as a value is a handle to the class object
        # inside the embedded interpreter (issue #628): its attributes read
        # through `ps_island_getattr` and the class itself calls through
        # `ps_island_fn_invoke`, like any other island definition.
        if node.id in self.island_classes:
            return self._island_class_handle(node.id, span)
        # An island class of another module taken as a value: the same
        # opaque handle, fetched from the defining module's namespace.
        floor = self.island_floor_classes.get(node.id)
        if floor is not None:
            module, cls = floor
            return self._island_floor_class_handle(node.id, module, cls, span)
        # boxed:end
        if node.id in self.classes:
            self.fail(node, "PS2002", f"class {node.id} is not a value")
        if node.id in self.sigs:
            if node.id in self.generic_fns:
                # A generic taken as a value inside an instantiated copy
                # resolves through the copy's own substitution (issue #2751):
                # the worker composition hands its generic worker to
                # threading.Thread inside the generic pool, and once the
                # pool instantiates, the worker's TypeVars are concrete.
                # Queue the matching instantiation and reference it exactly
                # the way a plain function value is referenced; a reference
                # outside any instantiation, or one the substitution leaves
                # open, keeps the honest fence.
                params, ret = self.sigs[node.id]
                from pyscriptc.lower._core import _sig_typevars

                tvars = _sig_typevars([*(tacc(param, "type") for param in params), ret])
                subst = getattr(self, "tv_subst", None) or {}
                if tvars and all(tv in subst for tv in tvars):
                    mapping = {tv: subst[tv] for tv in tvars}
                    emit = self._fn_instance(node, node.id, params, ret, mapping)
                    ftype = {
                        "kind": "func",
                        "params": [self._subst(tacc(param, "type"), mapping, node) for param in params],
                        "return": self._subst(ret, mapping, node),
                    }
                    return _closure_node(self._ir_name(emit), ftype, span)
                self.fail(node, "PS2002", f"{node.id} is generic and is not a value")
            # boxed:begin
            # The boxed tier (issue #612, Decision E): no cross-seam
            # callables in this stage. A function value that names an
            # island function (threading.Thread(target=fn), a first-class
            # alias) would need the callable to cross the seam, so it
            # fences naming the function and the typed idiom.
            if node.id in self.island_fns:
                self.fail(
                    node,
                    "PS2002",
                    f"{node.id} runs on the island and cannot be taken as a value in compiled code: "
                    "pass a small typed wrapper that calls it instead",
                )
            # boxed:end
            # A function referenced as a value: the closure wraps it with an
            # empty environment (the emitter adds a lazy env-first shim).
            params, ret = self.sigs[node.id]
            ftype = {"kind": "func", "params": [tacc(param, "type") for param in params], "return": ret}
            return _closure_node(self._ir_name(node.id), ftype, span)
        if node.id in EXCEPTIONS:
            self.fail(node, "PS2002", f"{node.id} is only lowered in raise and except")
        if node.id == "__file__":
            # A compiled binary has no source file next to it at run time,
            # so the dunder is the source's absolute path frozen at compile
            # time; resource trees beside the checkout keep working. When the
            # program stages sibling data (issue #1635), the frozen path
            # rides the rebase instead: at run time the staged
            # `pyscriptc-data` tree answers for paths under the program root
            # when it exists beside the binary, and the frozen text answers
            # when it does not.
            frozen = os.path.abspath(self.filename)
            if self.data_rebase_root:
                return self._abi_call(
                    "pyscriptc.data",
                    "rebase",
                    [
                        _const_text(frozen, "str", span),
                        _const_text(self.data_rebase_root, "str", span),
                        _const_text(self.data_rebase_name, "str", span),
                    ],
                    {"kind": "str"},
                    "ps_data_rebase",
                    span,
                )
            return _const_text(frozen, "str", span)
        self.fail(node, "PS2002", f"{node.id} is not a local or parameter")
        raise AssertionError("unreachable")

    def _const(self, node: ast.Constant, span: dict[str, Any]) -> dict[str, Any]:
        value = node.value
        if isinstance(value, bool):
            return _const_of(value, "bool", span)
        if isinstance(value, int):
            return _const_of(str(value), "int", span)
        if isinstance(value, float):
            return _const_of(repr(value), "float", span)
        if isinstance(value, str):
            # S2: str is a code-point sequence stored UTF-8, so any scalar
            # code point lowers; lone surrogates have no UTF-8 bytes and
            # stay fenced (the surrogate policy, divergences item 8).
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
                self.fail(node, "PS2005", "string literals with lone surrogates are not lowered")
            return _const_of(value, "str", span)
        if isinstance(value, bytes):
            return _const_of(value.decode("latin1"), "bytes", span)
        if value is None:
            return _const_none(span)
        self.fail(node, "PS2002", f"literal {type(value).__name__} is not lowered")
        raise AssertionError("unreachable")

    def _unary(self, node: ast.UnaryOp, span: dict[str, Any]) -> dict[str, Any]:
        operand = self._expr(node.operand)
        kind = tacc(tacc(operand, "type"), "kind")
        if not isinstance(node.op, ast.Not) and tget(tacc(operand, "type"), "island"):
            fname = {ast.USub: "neg", ast.UAdd: "pos", ast.Invert: "invert"}.get(type(node.op))
            if fname is None:
                self.fail(node, "PS2004", f"unary {_op_text(node.op)} on island objects is not lowered")
            return self._island_operator_invoke(node, fname, [operand], span)
        if isinstance(node.op, ast.USub) and kind == "int":
            return _unary_node("-", operand, {"kind": "int"}, span)
        if isinstance(node.op, ast.USub) and kind == "float":
            return _unary_node("-", operand, {"kind": "float"}, span)
        if isinstance(node.op, ast.Not) and kind == "bool":
            return _unary_node("not", operand, {"kind": "bool"}, span)
        not_truthy = kind in _TRUTHY or kind == "dynval" or tget(tacc(operand, "type"), "optional")
        if isinstance(node.op, ast.Not) and not_truthy:
            inner = self._truthy(operand, span)
            return _unary_node("not", inner, {"kind": "bool"}, span)
        if isinstance(node.op, ast.Not) and kind == "class" and not tget(tacc(operand, "type"), "island"):
            inner = self._truthy(operand, span)
            return _unary_node("not", inner, {"kind": "bool"}, span)
        if isinstance(node.op, ast.USub) and kind == "class" and tget(tacc(operand, "type"), "name") == "TimeDelta":
            return _unary_node("-", operand, tacc(operand, "type"), span)
        if isinstance(node.op, ast.UAdd) and kind in _NUMERIC:
            return operand
        if isinstance(node.op, ast.Invert) and kind == "int":
            return _unary_node("~", operand, {"kind": "int"}, span)
        if kind == "class" and tget(tacc(operand, "type"), "name") == "ndarray":
            from pyscriptc.lower._ndarray import _ndarray_unary

            return _ndarray_unary(self, node, operand, span)
        self.fail(node, "PS2004", f"unary {_op_text(node.op)} on {kind} is not lowered")
        raise AssertionError("unreachable")

    def _binary(self, node: ast.BinOp, span: dict[str, Any]) -> dict[str, Any]:
        if isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str):
            return self._percent(node, span)
        if self.cls_class is not None and (
            (isinstance(node.left, ast.Name) and node.left.id == "cls")
            or (isinstance(node.right, ast.Name) and node.right.id == "cls")
        ):
            # `cls` used as a value (issue #447): the id is a compile-time
            # constant with no runtime identity, so any operator use stays
            # fenced instead of silently computing on the id integer.
            self.fail(node, "PS2002", "cls is the compile-time class id and is not a value")
        if isinstance(node.op, ast.Add) and isinstance(node.right, ast.Tuple) != isinstance(node.left, ast.Tuple):
            # Variadic-tuple coherence (issue #2014): a tuple literal
            # concatenated with a variadic tuple - the list representation -
            # is the homogeneous sequence the context asks for, so the
            # non-literal side lowers first and the literal follows its
            # type. `(1,) + xs` and `xs + (3,)` both concatenate in CPython.
            if isinstance(node.right, ast.Tuple):
                left = self._expr(node.left)
                right = self._expr(
                    node.right, tacc(left, "type") if tacc(tacc(left, "type"), "kind") == "list" else None
                )
            else:
                right = self._expr(node.right)
                left = self._expr(
                    node.left, tacc(right, "type") if tacc(tacc(right, "type"), "kind") == "list" else None
                )
        else:
            left = self._expr(node.left)
            if tacc(tacc(left, "type"), "kind") == "class" and not tget(
                self.classes.get(tget(tacc(left, "type"), "name", ""), {}), "synthetic"
            ):
                left = self._pin_strict(left, self.prelude, span)
            right = self._expr(node.right)
        left_kind = tacc(tacc(left, "type"), "kind")
        right_kind = tacc(tacc(right, "type"), "kind")
        if tget(tacc(left, "type"), "island") or tget(tacc(right, "type"), "island"):
            # An island operand (a numpy array is the showcase): the operator
            # runs island-side through the operator module, which is the
            # abstract-object protocol itself - reflected dispatch and the
            # ndarray elementwise paths reproduce exactly (issue #93).
            return self._island_binop(node, left, right, span)
        if left_kind == "bool" or right_kind == "bool":
            self.fail(node, "PS2004", "bool arithmetic is not lowered (bool is a subclass of int in Python)")
        has_class_operand = left_kind == "class" or right_kind == "class"
        if isinstance(node.op, ast.Pow) and not has_class_operand:
            return self._pow(node, left, right, span)
        if isinstance(node.op, ast.Mod) and (left_kind not in _NUMERIC or right_kind not in _NUMERIC):
            if (
                not (_nd_is_ndarray(tacc(left, "type")) or _nd_is_ndarray(tacc(right, "type")))
                and not has_class_operand
            ):
                # Anything but a numeric `%` stays on the format-string path.
                # An array operand is the array's elementwise modulo, which
                # the ndarray path lowers.
                return self._percent(node, span)
        if isinstance(node.op, ast.BitOr):
            which = "union"
        elif isinstance(node.op, ast.BitAnd):
            which = "inter"
        elif isinstance(node.op, ast.Sub):
            which = "diff"
        elif isinstance(node.op, ast.BitXor):
            which = "xor"
        else:
            which = ""
        if (
            which
            and left_kind == "list"
            and right_kind == "list"
            and tget(tacc(left, "type"), "set")
            and tget(tacc(right, "type"), "set")
            and types_equal(tacc(tacc(left, "type"), "elem"), tacc(tacc(right, "type"), "elem"))
        ):
            return self._set_algebra(span, left, right, which)
        if (
            isinstance(node.op, ast.BitOr)
            and left_kind == "dict"
            and right_kind == "dict"
            and types_equal(tacc(tacc(left, "type"), "key"), tacc(tacc(right, "type"), "key"))
            and types_equal(tacc(tacc(left, "type"), "value"), tacc(tacc(right, "type"), "value"))
        ):
            # `a | b` is the fresh-dict union the splat display spells:
            # both operands already evaluated exactly once, the entries
            # apply left to right with the right overriding, exactly the
            # py3.9 operator. `|=` is the mutating update instead - the
            # augmented-assign path never reaches here.
            typ = tacc(left, "type")
            acc = self._temp("dictunion")
            tset(self.locals, acc, typ)
            self.prelude.append(_assign(acc, _dict_node([], typ, span), span))
            for source in (left, right):
                call = self._abi_call(
                    "builtins",
                    "dict.update",
                    [_name_node(acc, typ, span), source],
                    {"kind": "none"},
                    "ps_map_update",
                    span,
                )
                self.prelude.append(_expr_stmt_node(call, span))
            return _name_node(acc, typ, span)

        op_type = type(node.op)
        if left_kind in _NUMERIC and right_kind in _NUMERIC:
            if left_kind == "int" and right_kind == "int" and op_type in _INT_BIN:
                op = _INT_BIN[op_type]
                if op in {"//", "%"} and isinstance(node.right, ast.Name) and node.right.id in self.nonzero_ints:
                    # The guard-proven denominator carries the phantom
                    # nonzero refinement. The representation and value are
                    # still int; only the emitter's zero test is discharged.
                    op += "nz"
                return _binary_int(op, left, right, span)
            if op_type in _FLOAT_BIN:
                # A float operand — or `/` itself — lifts the int side through
                # sitofp, the same promotion `float(x)` emits.
                float_t = {"kind": "float"}
                if left_kind == "int":
                    left = _cast_node("int_to_float", left, float_t, span)
                if right_kind == "int":
                    right = _cast_node("int_to_float", right, float_t, span)
                return _binary_node(_FLOAT_BIN[op_type], left, right, float_t, span)
        if left_kind == right_kind and left_kind in {"str", "bytes"} and isinstance(node.op, ast.Add):
            return _binary_node("+", left, right, {"kind": left_kind}, span)
        if isinstance(node.op, ast.Add) and left_kind == "bytearray" and right_kind in {"bytearray", "bytes"}:
            # `ba + x` builds a fresh bytearray (issue #2477) - a copy of
            # both operands, never a mutation. The reversed `bytes + ba` is
            # CPython's TypeError, so the fence below keeps it.
            sym = "ps_seq_concat" if right_kind == "bytearray" else "ps_ba_concat_bytes"
            return self._abi_call("builtins", "concat", [left, right], {"kind": "bytearray"}, sym, span)
        if left_kind == "class" or right_kind == "class":
            if _nd_is_ndarray(tacc(left, "type")) or _nd_is_ndarray(tacc(right, "type")):
                return _ndarray_binary(self, node, left, right, span)
            return self._class_binary(node, left, right, span)
        joined = _const_list_concat(left, right, span)
        if joined is not None and isinstance(node.op, ast.Add):
            return joined
        if (
            isinstance(node.op, ast.Add)
            and left_kind == "list"
            and right_kind == "list"
            and not tget(tacc(left, "type"), "set")
            and not tget(tacc(right, "type"), "set")
            and types_equal(tacc(tacc(left, "type"), "elem"), tacc(tacc(right, "type"), "elem"))
        ):
            # `xs + ys` builds a fresh list; `xs += ys` reaches the same node
            # through the aug-assign rewrite, which makes += copy, not mutate.
            return self._abi_call(
                "builtins",
                "concat",
                [left, right],
                {"kind": "list", "elem": tacc(tacc(left, "type"), "elem")},
                "ps_seq_concat",
                span,
            )
        if isinstance(node.op, ast.Mult):
            if left_kind == "list" and right_kind == "int" and not tget(tacc(left, "type"), "set"):
                return self._abi_call("builtins", "repeat", [left, right], tacc(left, "type"), "ps_seq_repeat", span)
            if left_kind == "int" and right_kind == "list" and not tget(tacc(right, "type"), "set"):
                return self._abi_call("builtins", "repeat", [right, left], tacc(right, "type"), "ps_seq_repeat", span)
            for seq, count, seq_kind in ((left, right, left_kind), (right, left, right_kind)):
                if seq_kind in {"str", "bytes"} and tacc(tacc(count, "type"), "kind") == "int":
                    return self._abi_call(
                        "builtins", "str_repeat", [seq, count], tacc(seq, "type"), "ps_str_repeat", span
                    )
        self.fail(node, "PS2004", f"{_op_text(node.op)} on {left_kind} and {right_kind} is not lowered")
        raise AssertionError("unreachable")

    def _pow(
        self, node: ast.BinOp, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        """`base ** exp` is a loop of the existing int `*`, or a float `pow`.

        Both operands ints: the base and the exponent are stored once, then
        the accumulator starts at 1 and is multiplied `exp` times. `0 ** 0` is
        that 1. A float operand lifts the pair to `llvm.pow.f64`, and so does
        a constant negative exponent — `2 ** -1` is `0.5`, like CPython. A
        computed negative stays the old ValueError raise, since the result
        type is pinned int here and cannot become a float per operand.
        """
        left_kind = tacc(tacc(left, "type"), "kind")
        right_kind = tacc(tacc(right, "type"), "kind")
        if left_kind not in _NUMERIC or right_kind not in _NUMERIC:
            self.fail(node, "PS2004", "** is only lowered for int")
        float_t = {"kind": "float"}
        if left_kind == "float" or right_kind == "float" or (_static_int(right) or 0) < 0:
            if left_kind == "int":
                left = _cast_node("int_to_float", left, float_t, span)
            if right_kind == "int":
                right = _cast_node("int_to_float", right, float_t, span)
            return _binary_node("**", left, right, float_t, span)
        int_t = {"kind": "int"}
        base = self._temp("powb")
        exp = self._temp("powe")
        acc = self._temp("powa")
        idx = self._temp("powi")
        for name in (base, exp, acc, idx):
            tset(self.locals, name, int_t)
        base_n = _name(base, int_t, span)
        exp_n = _name(exp, int_t, span)
        acc_n = _name(acc, int_t, span)
        idx_n = _name(idx, int_t, span)
        self.prelude.extend(
            [
                _assign(base, left, span),
                _assign(exp, right, span),
                _if_node(
                    _compare_node("<", exp_n, _const_int(0, span), span),
                    [_raise_node("ValueError", span)],
                    [],
                    span,
                ),
                _assign(acc, _const_int(1, span), span),
                _assign(idx, _const_int(0, span), span),
                _while_node(
                    _compare_node("<", idx_n, exp_n, span),
                    [
                        _assign(acc, _binary_int("*", acc_n, base_n, span), span),
                        _assign(idx, _binary_int("+", idx_n, _const_int(1, span), span), span),
                    ],
                    span,
                ),
            ]
        )
        return _name(acc, int_t, span)

    def _list(self, node: ast.List, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        # An optional-of-list expectation (`list[str] | None`, a NamedTuple
        # field, a parameter default) proves the same shape the bare list
        # does: the display builds the tagged cell's payload. The unwrap is
        # local to the display, so the optional itself still wraps the
        # result at the assignment (issue #415, iniconfig's ParsedLine).
        if (
            expect is not None
            and tget(expect, "optional")
            and (tget(expect, "elem") is not None and not isinstance(tget(expect, "elem"), (str, int, bool, list)))
        ):
            inner = tacc(expect, "elem")
            if tget(inner, "kind") == "list":
                expect = inner
        if not node.elts:
            if expect is not None and tacc(expect, "kind") == "dynval":
                # `x == []` under a dynamic comparison: the empty list is the
                # empty list arm of the sum, so its element type is the sum.
                return _list_node([], {"kind": "list", "elem": {"kind": "dynval"}}, span)
            if expect is None or tacc(expect, "kind") != "list":
                self.fail(node, "PS1001", "an empty list needs a list annotation")
            return _list_node([], expect, span)
        starred = any(isinstance(elt, ast.Starred) for elt in node.elts)
        if starred:
            # `[0, *xs, 3]` builds the literal head, then extends it with each
            # starred list in source order (issue #1246). A starred operand
            # that is not a list of the display's element type fences; the
            # element type comes from the first unstarred element or the
            # annotation, so `[0, *xs]` and `[*xs, 3]` both lower.
            return self._starred_list(node, span, expect)
        elem_expect = tacc(expect, "elem") if expect and tacc(expect, "kind") == "list" else None
        if expect is not None and _type_kind(expect) == "dynval":
            # Issue #1267: a list boxed into the dynamic value's sum holds
            # the tagged cells, so the elements box the way a `list[object]`
            # display does and the container's own type is `list[dynval]`.
            elem_expect = expect
        elems = [self._expr(elt, elem_expect) for elt in node.elts]
        elem = tacc(elems[0], "type")
        if elem_expect is not None and _type_kind(elem_expect) == "class":
            elem = elem_expect
            for item in elems:
                item_type = tacc(item, "type")
                if (
                    not types_equal(item_type, elem)
                    and not _any_accepts(elem, item_type)
                    and not self._accepts_protocol(elem, item_type)
                    and not self._accepts_nominal(elem, item_type)
                ):
                    self.fail(node, "PS1003", "list elements have one type")
        else:
            for item in elems[1:]:
                if not types_equal(tacc(item, "type"), elem):
                    self.fail(node, "PS1003", "list elements have one type")
        typ = {"kind": "list", "elem": elem}
        if expect and tacc(expect, "kind") == "list":
            if _any_contains(expect) and not _any_contains(typ):
                # Issue #781: a concrete display satisfies an Any container
                # annotation; the display's type is the answer.
                return _list_node(elems, typ, span)
            self._expect(node, typ, expect, "list")
        return _list_node(elems, typ, span)

    def _starred_list(self, node: ast.List, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        """`[head..., *spread, tail...]` with list-typed spreads.

        The display lowers to a fresh list that the elements fill in
        source order: a plain element is pushed (`ps_list_push`) and a
        starred list is extended in place (`ps_seq_extend`). A starred
        str, a set, or an element mismatch keeps the PS2002 fence: the
        spread must be a list whose elements are the display's type.
        """
        elem_expect = tacc(expect, "elem") if expect and tacc(expect, "kind") == "list" else None
        # The element type: the annotation's element, the first plain
        # element's type, or the first spread's element type.
        elem_type: dict[str, Any] | None = elem_expect
        plain: list[ast.expr] = []
        spreads: list[ast.expr] = []
        for elt in node.elts:
            if isinstance(elt, ast.Starred):
                spreads.append(elt.value)
                continue
            plain.append(elt)
            if elem_type is None:
                elem_type = tacc(self._expr(elt, None), "type")
        for spread_node in spreads:
            spread = self._expr(spread_node, {"kind": "list", "elem": elem_type} if elem_type else None)
            if tacc(tacc(spread, "type"), "kind") != "list" or tget(tacc(spread, "type"), "set"):
                self.fail(spread_node, "PS2002", f"a starred list element is {_show(tacc(spread, 'type'))}, not a list")
            if elem_type is None:
                elem_type = tacc(tacc(spread, "type"), "elem")
            elif not types_equal(tacc(tacc(spread, "type"), "elem"), elem_type):
                self.fail(spread_node, "PS1003", "list elements have one type")
        if elem_type is None:
            self.fail(node, "PS1001", "a starred list needs an element type")
        typ = {"kind": "list", "elem": elem_type}
        if expect and tacc(expect, "kind") == "list":
            self._expect(node, typ, expect, "list")
        acc = self._temp("star")
        tset(self.locals, acc, typ)
        self.prelude.append(_assign(acc, _list_node([], typ, span), span))
        for elt in node.elts:
            if isinstance(elt, ast.Starred):
                spread = self._expr(elt.value, typ)
                call = self._abi_call(
                    "builtins",
                    "list.extend",
                    [_name(acc, typ, span), spread],
                    {"kind": "none"},
                    "ps_seq_extend",
                    span,
                )
                self.prelude.append(_expr_stmt_node(call, span))
                continue
            value = self._expr(elt, elem_type)
            if not types_equal(tacc(value, "type"), elem_type):
                self.fail(elt, "PS1003", "list elements have one type")
            push = self._abi_call(
                "builtins",
                "list.append",
                [_name(acc, typ, span), value],
                {"kind": "none"},
                "ps_list_push",
                span,
            )
            self.prelude.append(_expr_stmt_node(push, span))
        return _name(acc, typ, span)

    def _dict_unpacking(self, node: ast.Dict, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        """`{**d, "k": v, **e}` lowers as the accumulation CPython specifies:
        a fresh dict, then the unpacked sources and the keyed entries applied
        left to right, later entries overriding earlier ones. The display is
        an expression in any position, so the accumulation rides the prelude
        the way the pow loop does and the expression's value is the
        accumulator's readback. The homogeneity rule is the display's own: one
        key type and one value type across the keyed entries and every
        unpacked source."""
        key_expect = tacc(expect, "key") if expect and tacc(expect, "kind") == "dict" else None
        val_expect = tacc(expect, "value") if expect and tacc(expect, "kind") == "dict" else None
        entries = []
        key_t = key_expect
        val_t = val_expect
        for key_node, val_node in zip(node.keys, node.values, strict=True):
            if key_node is None:
                source = self._expr(val_node)
                if tacc(tacc(source, "type"), "kind") != "dict":
                    self.fail(val_node, "PS1003", "dict unpacking takes a dict")
                entries.append((None, source))
                if key_t is None:
                    key_t = tacc(tacc(source, "type"), "key")
                    val_t = tacc(tacc(source, "type"), "value")
            else:
                key = self._expr(key_node, key_expect)
                value = self._expr(val_node, val_expect)
                entries.append((key, value))
                if key_t is None:
                    key_t = tacc(key, "type")
                    val_t = tacc(value, "type")
        if tacc(key_t, "kind") not in {"int", "str"} and not self._tuple_key_ok(key_t):
            self.fail(node, "PS2002", "dict keys are int or str")
        typ = {"kind": "dict", "key": key_t, "value": val_t}
        acc = self._temp("dictunpack")
        tset(self.locals, acc, typ)
        self.prelude.append(_assign(acc, _dict_node([], typ, span), span))
        for key, value in entries:
            if key is None:
                self._expect(node, tacc(tacc(value, "type"), "key"), key_t, "dict unpacking key")
                self._expect(node, tacc(tacc(value, "type"), "value"), val_t, "dict unpacking value")
                call = self._abi_call(
                    "builtins",
                    "dict.update",
                    [_name_node(acc, typ, span), value],
                    {"kind": "none"},
                    "ps_map_update",
                    span,
                )
                self.prelude.append(_expr_stmt_node(call, span))
            else:
                self._expect(node, tacc(key, "type"), key_t, "dict")
                self._expect(node, tacc(value, "type"), val_t, "dict")
                self.prelude.append(
                    _ir.setitem_stmt(
                        dict_to_node(_name_node(acc, typ, span)),
                        dict_to_node(key),
                        dict_to_node(value),
                        _mk_span(span),
                    )
                )
        return _name_node(acc, typ, span)

    def _dict(self, node: ast.Dict, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        if not node.keys:
            if expect is not None and tacc(expect, "kind") == "dynval":
                return _dict_node([], {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "dynval"}}, span)
            if expect is None or tacc(expect, "kind") != "dict":
                self.fail(node, "PS1001", "an empty dict needs a dict annotation")
            return _dict_node([], expect, span)
        if any(key is None for key in node.keys):
            return self._dict_unpacking(node, span, expect)
        key_expect = tacc(expect, "key") if expect and tacc(expect, "kind") == "dict" else None
        val_expect = tacc(expect, "value") if expect and tacc(expect, "kind") == "dict" else None
        if expect is not None and _type_kind(expect) == "dynval":
            # Issue #1267: a dict boxed into the dynamic value's sum holds
            # the tagged cells, so the values box the way a `dict[str,
            # object]` display does and the container's own value type is
            # the sum.
            val_expect = expect
        pairs = []
        for key_node, val_node in zip(node.keys, node.values, strict=True):
            assert key_node is not None
            key = self._expr(key_node, key_expect)
            value = self._expr(val_node, val_expect)
            pairs.append({"key": key, "value": value})
        key_t = tacc(tacc(pairs[0], "key"), "type")
        val_t = tacc(tacc(pairs[0], "value"), "type")
        if tacc(key_t, "kind") not in {"int", "str"} and not self._tuple_key_ok(key_t):
            self.fail(node, "PS2002", "dict keys are int or str")
        if tacc(val_t, "kind") == "bool" and not (
            expect and tget(expect, "kind") == "dict" and tget(tget(expect, "value", {}), "kind") == "dynval"
        ):
            # A `dict[str, dynval]` display takes a bool: it is an arm of the
            # dynamic value sum (issue #1226). Everywhere else the bool
            # dict-value slot stays fenced.
            self.fail(node, "PS2002", "dict values of bool are not lowered")
        if val_expect is not None and _type_kind(val_expect) == "class":
            val_t = val_expect
            for pair in pairs:
                value_type = tacc(tacc(pair, "value"), "type")
                if (
                    not types_equal(value_type, val_t)
                    and not _any_accepts(val_t, value_type)
                    and not self._accepts_protocol(val_t, value_type)
                    and not self._accepts_nominal(val_t, value_type)
                ):
                    self.fail(node, "PS1003", "dict entries have one key type and one value type")
        for pair in pairs[1:]:
            if not types_equal(tacc(tacc(pair, "key"), "type"), key_t):
                self.fail(node, "PS1003", "dict entries have one key type and one value type")
            if not (val_expect is not None and _type_kind(val_expect) == "class") and not types_equal(
                tacc(tacc(pair, "value"), "type"), val_t
            ):
                self.fail(node, "PS1003", "dict entries have one key type and one value type")
        typ = {"kind": "dict", "key": key_t, "value": val_t}
        if expect and tacc(expect, "kind") == "dict":
            if _any_contains(expect) and not _any_contains(typ):
                # Issue #781: a concrete display satisfies an Any container
                # annotation; the display's type is the answer, and the
                # annotation's shape rode down as the element expectation.
                return _dict_node(pairs, typ, span)
            if _type_kind(tacc(expect, "value")) == "dynval":
                # Issue #1226: a `dict[str, object]` display boxes each value
                # into the dynamic value's cell. The values rode down as the
                # element expectation, so each one is already boxed; the
                # display's value type is the sum, not the concrete type.
                return _dict_node(pairs, {"kind": "dict", "key": key_t, "value": tacc(expect, "value")}, span)
            self._expect(node, typ, expect, "dict")
        return _dict_node(pairs, typ, span)

    def _subscript(
        self, node: ast.Subscript, span: dict[str, Any], expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if isinstance(node.slice, ast.Slice):
            return self._slice(node, span, expect)
        if self._is_environ(node.value):
            index = self._expr(node.slice)
            if tacc(tacc(index, "type"), "kind") != "str":
                self.fail(node, "PS1003", "an os.environ key is str")
            return self._abi_call("os", "environ.getitem", [index], {"kind": "str"}, "ps_os_getenv", span)
        value = self._expr(node.value)
        # Issue #1368: a dict's key may be a tuple, and a tuple display
        # unifies with the dict's key type, so the index lowers under that
        # type (`d["a", None]` against `dict[tuple[str, str | None], int]`
        # boxes the None arm into the key tuple's field optional).
        index_expect = None
        if tacc(tacc(value, "type"), "kind") == "dict" and self._tuple_key_ok(tacc(tacc(value, "type"), "key")):
            index_expect = tacc(tacc(value, "type"), "key")
        index = self._expr(node.slice, index_expect)
        kind = tacc(tacc(value, "type"), "kind")
        # boxed:begin
        if tget(tacc(value, "type"), "island"):
            return self._island_getitem(node, value, index, span, expect)
        # boxed:end
        if kind == "class" and tget(self.classes.get(tacc(tacc(value, "type"), "name"), {}), "tuple"):
            return self._tuple_subscript(node, value, span)
        if kind == "class" and not tget(tacc(value, "type"), "island"):
            # The container resolution (decision 2026-11-23, O3b): a class
            # operand with a `__getitem__` definer takes the index as the
            # one argument; slices and tuple indexes keep their fences.
            called = self._getitem_dispatch(node, value, index, span)
            if called is not None:
                return called
        if kind == "list" and tget(tacc(value, "type"), "set"):
            self.fail(node, "PS2002", "a set has no subscript")
        if _nd_is_ndarray(tacc(value, "type")):
            return self._ndarray_subscript(node, value, index, span, expect)
        if kind == "list":
            if tacc(tacc(index, "type"), "kind") != "int":
                self.fail(node, "PS1003", "a list index is int")
            result = self._resolve_any_read(node, tacc(tacc(value, "type"), "elem"), expect)
        elif kind == "dict":
            self._expect(node, tacc(index, "type"), tacc(tacc(value, "type"), "key"), "dict key")
            result = self._resolve_any_read(node, tacc(tacc(value, "type"), "value"), expect)
            if tget(tacc(value, "type"), "counter") or tget(tacc(value, "type"), "defaultdict"):
                return self._defaulted_subscript(node, value, index, span)
        elif kind == "str":
            if tacc(tacc(index, "type"), "kind") != "int":
                self.fail(node, "PS1003", "a str index is int")
            result = {"kind": "str"}
        elif kind == "bytes":
            if tacc(tacc(index, "type"), "kind") != "int":
                self.fail(node, "PS1003", "a bytes index is int")
            result = {"kind": "int"}
        elif kind == "bytearray":
            if tacc(tacc(index, "type"), "kind") != "int":
                self.fail(node, "PS1003", "a bytearray index is int")
            result = {"kind": "int"}
        elif kind == "class" and tget(tacc(value, "type"), "name") == "Deque":
            if tacc(tacc(index, "type"), "kind") != "int":
                self.fail(node, "PS1003", "a deque index is int")
            if not thas(tacc(value, "type"), "elem"):
                self.fail(node, "PS2002", "this deque has no element type")
            result = tacc(tacc(value, "type"), "elem")
        else:
            self.fail(node, "PS2002", "subscript is lowered for list, dict, str, bytes, and bytearray")
        read = _subscript_node(value, index, result, span)
        if expect is not None:
            return self._dyn_checked_read(read, expect, span)
        return read

    def _resolve_any_read(self, node: ast.expr, elem: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        """The value type of a read out of an Any container (issue #781).

        The container's shape is known, the element type is not: the `any`
        slot has to be proven at the read site from a sound local source.
        Two proofs are accepted: the read expression itself expects a type
        (the assignment target's annotation, a call's parameter table, the
        comparison operand), or the checker bridge's answer for the read
        expression. A read nothing proves fences with PS1107, the code that
        names the unresolved read, instead of guessing.
        """
        if tacc(elem, "kind") != "any":
            return elem
        if expect is not None and tacc(expect, "kind") != "any":
            self._any_proven[node.lineno, node.col_offset] = expect
            return expect
        proven = self._bridge_type(node)
        if proven is not None:
            self._any_proven[node.lineno, node.col_offset] = proven
            return proven
        self.fail(
            node,
            "PS1107",
            f"the element type of this read is unresolved ({_show(elem)} container); "
            "annotate the read site or use a concretely typed container",
        )
        raise AssertionError("unreachable")

    def _defaulted_subscript(
        self, node: ast.Subscript, value: dict[str, Any], index: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        """`c[k]` on a Counter or defaultdict: the missing-key read CPython performs.

        A Counter read yields 0 without inserting. A defaultdict read inserts a
        fresh default (the zero value of the annotation's value type) then
        returns it. Both pin the dict and key to prelude temps and guard the
        raw subscript with `k in d`, like `dict.setdefault`.
        """
        dtyp = tacc(value, "type")
        key_t, val_t = tacc(dtyp, "key"), tacc(dtyp, "value")
        d_t = self._temp("dfd").replace(".", "_")
        k_t = self._temp("dfk").replace(".", "_")
        v_t = self._temp("dfv").replace(".", "_")
        tset(self.locals, d_t, dtyp)
        tset(self.locals, k_t, key_t)
        tset(self.locals, v_t, val_t)
        for t, v in ((d_t, value), (k_t, index)):
            self.prelude.append(_assign_node(t, v, span))
        getitem = _subscript_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), val_t, span)
        then = [_assign_node(v_t, getitem, span)]
        if tget(dtyp, "counter"):
            other = [_assign_node(v_t, _zero(val_t, span), span)]
        else:
            other = [
                _setitem_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), _zero(val_t, span), span),
                _assign_node(v_t, getitem, span),
            ]
        cond = _contains_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), span, negated=False)
        self.prelude.append(_if_node(cond, then, other, span))
        return _name(v_t, val_t, span)

    def _attribute(
        self, node: ast.Attribute, span: dict[str, Any], expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        member = self._enum_member_attr(node, span)
        if member is not None:
            return member
        if (
            node.attr in {"major", "minor", "micro", "releaselevel", "serial"}
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "version_info"
            and isinstance(node.value.value, ast.Name)
        ):
            # sys.version_info.major and friends fold against the declared
            # target's CPython, the way the compare fold in _entry does: the
            # program's world is target.json, not the tool host.
            binding = self.bindings.get(node.value.value.id)
            if (
                binding is not None
                and binding.kind == "module"
                and binding.module == "sys"
                and not binding.rooted
                and not binding.queued
            ):
                if node.attr == "releaselevel":
                    return _const_of("final", "str", span)
                if node.attr == "serial":
                    return _const_of(0, "int", span)
                index = {"major": 0, "minor": 1, "micro": 2}[node.attr]
                return _const_of(TARGET_VERSION_INFO[index], "int", span)
        if (
            isinstance(node.value, ast.Call)
            and node.attr == "name"
            and self._is_mod(node.value, "threading", "current_thread")
        ):
            return self._abi_call("threading", "current_thread.name", [], {"kind": "str"}, "ps_thread_name", span)
        resolved = self._resolve_module(node)
        if resolved is not None:
            dotted, module, member, status = resolved
            if status == "erased":
                note = typing_note(member)
                if note is not None:
                    self.fail(node, "PS2002", note)
                self.fail(node, "PS2002", f"{dotted} is a typing name and is not a value")
            if status == "pkg":
                item = self._pkg_item(node, module, member)
                if tacc(item, "kind") == "const":
                    return self._reify_module_constant(tacc(item, "value"), span)
                if tacc(item, "kind") == "class":
                    self.fail(node, "PS2002", f"class {dotted} is not a value")
                self.fail(node, "PS2002", f"{dotted} is a function and is not a value")
            if status == "queued":
                self._queued(node, dotted)
            if status == "value":
                self.fail(node, "PS2002", f"module {dotted} is not a value in the static subset")
            if module == "math" and member in MATH_CONSTANTS:
                return _const_of(MATH_CONSTANTS[member], "float", span)
            if member in {"int32", "int64", "float32", "float64", "bool_"}:
                # `np.int32` as a value: the dtype object of the name (T3).
                # The kwarg spellings (`dtype=np.int32`) fold syntactically
                # upstream and never reach here; this arm is the object read
                # itself - assignment, comparison, or passing the dtype as a
                # value. `bool_` is numpy's spelling of the bool dtype.
                from pyscriptc.restlower._ndarray import _DTYPES, _nddtype_construct  # noqa: PLC0415  # local import avoids the cycle

                dtype_name = "bool" if member == "bool_" else member
                if member in _DTYPES or member == "bool_":
                    # Only the compile-native module: an `import numpy`
                    # binding is the boxed island, where the attribute read
                    # is the island's own object and marshalling a native
                    # nddtype would fence.
                    if module == "pyscriptc_ndarray":
                        return _nddtype_construct(self, dtype_name, span)
            constant = module_constant(module, member)
            if constant is not None:
                value, typ = constant
                return _const_node(value, typ, span)
            if module == "sys" and member == "argv":
                return self._abi_call("sys", "argv", [], {"kind": "list", "elem": {"kind": "str"}}, "ps_argv_get", span)
            if module == "sys" and member in {"stdout", "stderr", "stdin"}:
                # The std streams as values (the csv.writer(sys.stdout) shape):
                # the runtime wraps the CRT stream in the same PsIO handle a
                # fopen produces, typed TextIO so the io method rows resolve.
                return self._abi_call("sys", member, [], {"kind": "class", "name": "TextIO"}, "ps_io_" + member, span)
            class_const = class_constant(module, member)
            if class_const is not None:
                typ, symbol = class_const
                return self._abi_call(module, member, [], type_to_dict(typ), symbol, span)
            if (module == "math" and member in MATH_ROW_BINDABLE) or wave_function(module, member) is not None:
                self.fail(node, "PS2002", f"{dotted} is a function and is not a value")
            if thas(SPECIAL_FUNCTIONS.get(module, frozenset()), member) or member_callable(module, member):
                self.fail(node, "PS2002", f"{dotted} is a function and is not a value")
            manifest = self._ffi_module(module)
            if manifest is not None:
                found_const = manifest.const(member)
                if found_const is not None:
                    return _const_node(
                        found_const.value,
                        type_ir(found_const.type, manifest.handle_names),
                        span,
                    )
                if manifest.handle(member) is not None:
                    # A handle name is a type, not a value (issue #224).
                    self.fail(node, "PS4014", f"{dotted} is a handle type, not a value")
                if manifest.function(member) is not None:
                    self.fail(node, "PS2002", f"{dotted} is a function and is not a value")
                self.fail(node, "PS2001", f"{dotted} is not in the FFI manifest of {module}")
            note = inspect_note(member) if module == "inspect" else None
            if note is not None:
                self.fail(node, "PS2001", note)
            self.fail(node, "PS2001", f"{dotted} is not in the lowered subset of {module}")
        class_name = self.class_aliases.get(node.value.id, node.value.id) if isinstance(node.value, ast.Name) else None
        if class_name == "cls" and self.cls_class is not None:
            # `cls.attr` inside a classmethod (issue #447, divergence 10).
            class_name = self.cls_class
        if class_name is not None and class_name in self.classes:
            info = self.classes[class_name]
            if tget(info, "enum"):
                member = tacc(info, "members").get(node.attr)
                if member is None:
                    self.fail(node, "PS2001", f"{node.value.id}.{node.attr} is not an enum member")
                # A StrEnum member is a str (issue #451): CPython's StrEnum
                # members are strs, so the member reads as the text the body
                # spelled. Every other enum in the subset reads as the
                # integer it spelled.
                kind = self._enum_value_kind(class_name)
                return _const_of(str(member), kind, span)
            const = self._class_const(class_name, node.attr)
            if const is not None:
                return self._reify_module_constant(const, span)
            if self.cls_class == class_name and self._class_ids.of(class_name) != 0:
                # `cls.attr` inside a classmethod (issue #447): CPython reads
                # the attribute off the cls object; the static subset has no
                # class object, so the read resolves at compile time against
                # the method's own class. Constants and runtime slots use the
                # ordinary resolution; a bound method rides the closure lane.
                runtime = self._class_runtime_attr(class_name, node.attr)
                if runtime is not None:
                    owner, attr_type = runtime
                    return self._class_attr_read(owner, node.attr, attr_type, span)
                method_sig = tacc(self.classes[class_name], "methods").get(node.attr)
                if method_sig is not None:
                    owner = tget(self.classes[class_name], "method_owner", {}).get(node.attr, class_name)
                    if tacc(self.classes[class_name], "method_kind").get(node.attr) == "property":
                        self.fail(node, "PS2002", f"{class_name}.{node.attr} is a property and not a class value")
                    params = (
                        [tacc(param, "type") for param in method_sig[0][1:]]
                        if tacc(self.classes[class_name], "method_kind").get(node.attr) == "class"
                        else [tacc(param, "type") for param in method_sig[0]]
                    )
                    return _closure_node(
                        f"cls.{owner}.{node.attr}", {"kind": "func", "params": params, "return": method_sig[1]}, span
                    )
                self.fail(node, "PS2001", f"{class_name}.{node.attr} is not a field")
            runtime = self._class_runtime_attr(class_name, node.attr)
            if runtime is not None:
                owner, attr_type = runtime
                descriptor = self._descriptor_method(attr_type, "__get__")
                if descriptor is not None:
                    # `C.x` calls `__get__(None, C)` in CPython: the null
                    # spelling exists when the hook types obj as `Owner |
                    # None` (the annotation the checker accepts for the
                    # class-level read), and the dispatch is the same static
                    # call the instance read makes.
                    vcls, method_owner, sig = descriptor
                    null_obj = self._descriptor_null_obj(sig, span)
                    if null_obj is not None:
                        from pyscriptc.lower._classes import _function_call

                        cls_arg = self._descriptor_owner_arg(vcls, "__get__", sig, class_name, span, node)
                        reread = self._class_attr_read(owner, node.attr, attr_type, span)
                        return _function_call(f"cls.{method_owner}.__get__", [reread, null_obj, cls_arg], sig[1], span)
                return self._class_attr_read(owner, node.attr, attr_type, span)
            if tget(info, "method_kind", {}).get(node.attr) == "property":
                # D4a (issue #439): `C.a` reads the property object itself in
                # CPython. The compiled subset has no descriptor objects, so
                # the class-level read fences with its own message instead
                # of the generic "class is not a value" one.
                self.fail(
                    node,
                    "PS2002",
                    f"{class_name}.{node.attr} reads the property object: the subset has no "
                    "descriptor objects (read it on an instance)",
                )
        value = self._expr(node.value)
        read = path_attribute(self, value, node.attr, self._lookup_attr(value, node.attr, span, node, expect), span)
        if isinstance(node.value, ast.Name):
            # A `base.attr is not None` proof narrows the attribute read to
            # the tagged value, the same rule a narrowed local name follows.
            narrowed = self.opt_unwrap.get(f"{node.value.id}.{node.attr}")
            if narrowed is not None:
                return _attr_node(read, "_val", tacc(narrowed, "elem"), span)
        return read

    def _call(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None = None) -> dict[str, Any]:
        if isinstance(node.func, ast.Name):
            return self._call_name(node, span, expect)
        if isinstance(node.func, ast.Attribute):
            return self._call_attr(node, span, expect)
        target = self._expr(node.func)
        if tacc(tacc(target, "type"), "kind") == "func":
            # `d["f"](x)`, `make()(x)`: an indirect call through a callable
            # cell. Callable annotations carry bare types, no names.
            params = [
                {"name": f"_{index}", "type": typ} for index, typ in enumerate(tacc(tacc(target, "type"), "params"))
            ]
            args = self._fill_args(node, params, "call")
            return _value_call(target, args, tacc(tacc(target, "type"), "return"), span)
        self.fail(node, "PS2002", "this call is not lowered")
        raise AssertionError("unreachable")

    def _truthy(self, expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        kind = tacc(tacc(expr, "type"), "kind")
        if kind == "bool":
            return expr
        if tget(tacc(expr, "type"), "optional"):
            return self._opt_truthy(expr, span)
        if kind == "int":
            return _compare("!=", expr, _const_int(0, span), span)
        if kind == "float":
            zero = _const_of("0.0", "float", span)
            return _compare("!=", expr, zero, span)
        if kind == "class" and not tget(tacc(expr, "type"), "island"):
            dispatched = self._truthy_dispatch(ast.Pass(), expr, span)
            if dispatched is not None:
                return dispatched
            return _const_bool(True, span)
        if kind in {"str", "bytes", "list", "dict"}:
            length = _builtin_call("len", [expr], {"kind": "int"}, span)
            return _compare("!=", length, _const_int(0, span), span)
        if kind == "union":
            return self._union_truthy(expr, span)
        if kind == "dynval":
            # The runtime dispatches on the cell's arm (ps_dyn_truth): the
            # empty str/seq/map and the zero/none scalars are falsy.
            return self._abi_call("builtins", "dyn.truth", [expr], {"kind": "bool"}, "ps_dyn_truth", span)
        self.fail(ast.Pass(), "PS2004", f"and/or on {kind} is not lowered")
        raise AssertionError("unreachable")

    def _union_repr(self, expr: dict[str, Any], node: ast.AST, span: dict[str, Any]) -> dict[str, Any]:
        """`repr()` of a mixed union, dispatched on its closed tag."""
        result = self._temp("unionreprout")
        tset(self.locals, result, {"kind": "str"})
        self.prelude.append(_assign_node(result, _const_str("", span), span))

        def reps(projected: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
            kind = _type_kind(arm)
            style = "percent"
            if kind == "class":
                called = self._dunder_call(node, projected, "__repr__", [], span)
                if called is not None:
                    return called
                self.fail(node, "PS2004", f"repr of {_show(arm)} is not lowered")
            if kind == "list":
                if tget(arm, "set") or _type_kind(tacc(arm, "elem")) not in {"int", "float", "str", "bytes"}:
                    self.fail(node, "PS2002", "repr needs scalar list elements")
            elif kind == "dict":
                if _type_kind(tacc(arm, "key")) not in {"int", "str"} or _type_kind(tacc(arm, "value")) not in {
                    "int",
                    "float",
                    "str",
                    "bytes",
                }:
                    self.fail(node, "PS2002", "repr needs scalar dict keys and values")
                style = "map"
            elif kind not in {"int", "float", "str", "bool", "bytes"}:
                self.fail(node, "PS2004", f"repr of {_show(arm)} is not lowered")
            out = self._abi_call(
                "builtins", "format", [_const_str("%r", span), projected], {"kind": "str"}, "ps_str_format", span
            )
            tset(out, "format_style", style)
            return out

        self.prelude.extend(self._union_dispatch_statements(expr, result, span, reps))
        return _name_node(result, {"kind": "str"}, span)

    def _union_len(self, expr: dict[str, Any], node: ast.AST, span: dict[str, Any]) -> dict[str, Any]:
        """`len()` of a union whose closed arms all have a length."""
        result = self._temp("unionlen")
        tset(self.locals, result, {"kind": "int"})
        self.prelude.append(_assign_node(result, _const_int(0, span), span))

        def length(projected: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
            kind = _type_kind(arm)
            if kind in {"str", "bytes", "list", "dict"}:
                return _builtin_call("len", [projected], {"kind": "int"}, span)
            if kind == "class":
                cls = self.classes.get(str(tget(arm, "name", "")), {})
                if tget(cls, "tuple"):
                    return _const_int(len(tget(cls, "fields", [])), span)
                called = self._len_dispatch(node, projected, span)
                if called is not None:
                    return called
            self.fail(node, "PS2002", f"len of {_show(arm)} is not lowered")
            raise AssertionError("unreachable")

        self.prelude.extend(self._union_dispatch_statements(expr, result, span, length))
        return _name_node(result, {"kind": "int"}, span)

    def _union_truthy(self, expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Truthiness of a mixed union, dispatched on its closed tag."""
        result = self._temp("uniontruth")
        tset(self.locals, result, {"kind": "bool"})
        self.prelude.append(_assign_node(result, _const_bool(False, span), span))

        def truth(projected: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
            return self._truthy(projected, span)

        self.prelude.extend(self._union_dispatch_statements(expr, result, span, truth))
        return _name_node(result, {"kind": "bool"}, span)

    def _mixed_cond_kind(self, kind: str) -> bool:
        return kind == "bool" or kind in _TRUTHY or kind in {"dynval", "union", "class"}

    def _bool_operand(self, node: ast.expr, as_cond: bool) -> dict[str, Any]:
        if as_cond and isinstance(node, ast.BoolOp):
            return self._boolop(node, span_of(node, self.filename), as_cond=True)
        return self._expr(node)

    def _boolop(
        self, node: ast.BoolOp, span: dict[str, Any], *, as_cond: bool = False, expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Same-type `and`/`or` still yields the operand.

        A mixed `and`/`or` lowers as the truthiness of each side joined by bool
        `and`/`or`, so the result is always a bool. That diverges from CPython,
        where `a or b` returns the deciding operand with its own type; the IR
        has no tagged union for `T_a | T_b` (epic E3c). The right side is
        evaluated only when the left does not decide it.
        """
        op_and = isinstance(node.op, ast.And)
        first = self._bool_operand(node.values[0], as_cond)
        typ = tacc(first, "type")
        if tget(typ, "optional"):
            if len(node.values) != 2:
                self.fail(node, "PS2004", "and/or on an optional joins two values")
            return self._opt_boolop(node, first, op_and, span)
        kind0 = tacc(typ, "kind")
        classish = kind0 == "class" and not tget(typ, "island")
        if kind0 not in _TRUTHY | {"bool", "float", "dynval"} and not classish:
            self.fail(node, "PS2004", f"and/or on {tacc(typ, 'kind')} is not lowered")
        temp = self._temp("boolop")
        tset(self.locals, temp, typ)
        self.prelude.append(_assign_node(temp, first, span))
        proven: set[str] = set()
        dyn_proven: dict[str, dict[str, Any]] = {}
        union_proven: dict[str, dict[str, Any]] = {}
        for index, value_node in enumerate(node.values[1:], start=1):
            when_true, when_false = self._narrow_names(node.values[index - 1])
            proven |= when_true if op_and else when_false
            if op_and:
                dyn_true, _ = self._narrow_dyn_names(node.values[index - 1])
                for name, arm in dyn_true.items():
                    if name in dyn_proven and not types_equal(dyn_proven[name], arm):
                        dyn_proven.pop(name)
                        continue
                    tset(dyn_proven, name, arm)
                union_true, _ = self._narrow_union_names(node.values[index - 1])
                for name, arm in union_true.items():
                    if name in union_proven and not types_equal(union_proven[name], arm):
                        union_proven.pop(name)
                        continue
                    tset(union_proven, name, arm)
            saved = self.prelude
            self.prelude = []
            right = self._narrowed_dyn(
                dyn_proven,
                value_node,
                lambda value_node=value_node, proven=proven, union_proven=union_proven: self._narrowed_union(
                    union_proven,
                    value_node,
                    lambda: self._narrowed(proven, value_node, lambda: self._bool_operand(value_node, as_cond)),
                ),
            )
            inner = self.prelude
            self.prelude = saved
            if not types_equal(tacc(right, "type"), typ):
                left_ok = self._mixed_cond_kind(tacc(typ, "kind"))
                right_ok = self._mixed_cond_kind(tacc(tacc(right, "type"), "kind"))
                if not left_ok or not right_ok:
                    self.fail(node, "PS2004", "and/or across two types is not lowered")
                if not as_cond and (expect is None or tget(expect, "kind") != "bool"):
                    # `int(x or 0)` reads the deciding operand in CPython
                    # (#1706). The join degrades it to bool here because the
                    # IR has no tagged union for `T_a | T_b` (epic E3c), so
                    # only a consumer that provably wants the truthiness -
                    # a condition or a bool-typed slot - composes honestly.
                    self.fail(
                        node,
                        "PS2004",
                        "mixed-type and/or in value position returns the deciding operand in CPython, "
                        "which the IR cannot represent yet (needs tagged unions, epic E3c); "
                        "if the truthiness is the intent, wrap the join in bool(...) or annotate the slot as bool",
                    )
                if tacc(typ, "kind") != "bool":
                    bool_temp = self._temp("cond")
                    tset(self.locals, bool_temp, {"kind": "bool"})
                    self.prelude.append(_assign_node(bool_temp, self._truthy(_name(temp, typ, span), span), span))
                    temp = bool_temp
                    typ = {"kind": "bool"}
                inner.append(_assign_node(temp, self._truthy(right, span), span))
            else:
                inner.append(_assign_node(temp, right, span))
            cond = self._truthy(_name(temp, typ, span), span)
            if not op_and:
                cond = _unary_node("not", cond, {"kind": "bool"}, span)
            self.prelude.append(_if_node(cond, inner, [], span))
        return _name(temp, typ, span)

    def _ifexp(self, node: ast.IfExp, span: dict[str, Any], expect: dict[str, Any] | None = None) -> dict[str, Any]:
        """`a if cond else b` is the if statement BoolOp already uses.

        The condition is whatever `if` already accepts. Both operands lower to
        one type. Each operand's statements sit in its own branch, so the
        untaken call does not run. A nested conditional is the same desugar.
        """
        cond = self._bool_cond(node.test)
        saved = self.prelude
        self.prelude = []
        when_true, when_false = self._narrow_names(node.test)
        try:
            body = self._narrowed(when_true, node, lambda: self._expr(node.body, expect))
            body_pre = self.prelude
            self.prelude = []
            # An empty display (`[]`, `{}`, `set()`) says nothing on its own;
            # the other arm's type is the proof, the same rule an annotated
            # assignment target follows. The first arm lowers first, and an
            # empty-display sibling re-lowers against its type (issue #415:
            # iniconfig's `[data] if data else []`).
            orelse_expect = expect
            if _is_empty_display(node.orelse) and not _is_empty_display(node.body):
                orelse_expect = tacc(body, "type")
            orelse = self._narrowed(when_false, node, lambda: self._expr(node.orelse, orelse_expect))
            orelse_pre = self.prelude
            if _is_empty_display(node.body) and not _is_empty_display(node.orelse):
                # The empty display sat in the true arm: re-lower both sides
                # with the false arm's type as the expectation. The lowered
                # true-arm nodes are discarded; the peek-free re-lower keeps
                # the effects on the right side.
                self.prelude = []
                body = self._narrowed(when_true, node, lambda: self._expr(node.body, tacc(orelse, "type")))
                body_pre = self.prelude
        finally:
            self.prelude = saved
        if not types_equal(tacc(body, "type"), tacc(orelse, "type")):
            # A dynamic arm already contains None, so `x if c else None`
            # unifies on the dynamic value without an optional wrapper.
            body_kind = tacc(tacc(body, "type"), "kind")
            orelse_kind = tacc(tacc(orelse, "type"), "kind")
            if body_kind == "dynval" and orelse_kind == "none":
                saved = self.prelude
                self.prelude = orelse_pre
                orelse = self._dyn_box(orelse, span, node)
                orelse_pre = self.prelude
                self.prelude = saved
            elif orelse_kind == "dynval" and body_kind == "none":
                saved = self.prelude
                self.prelude = body_pre
                body = self._dyn_box(body, span, node)
                body_pre = self.prelude
                self.prelude = saved

        if not types_equal(tacc(body, "type"), tacc(orelse, "type")):
            # `x if c else None` (or a bare T against an optional) unifies on
            # the optional: the other arm is boxed into the same tagged cell.
            opt_typ = None
            if tget(tacc(body, "type"), "optional"):
                opt_typ = tacc(body, "type")
            elif tget(tacc(orelse, "type"), "optional"):
                opt_typ = tacc(orelse, "type")
            elif tacc(tacc(body, "type"), "kind") == "none" and tacc(tacc(orelse, "type"), "kind") != "none":
                opt_typ = self._opt_type(tacc(orelse, "type"), node)
            elif tacc(tacc(orelse, "type"), "kind") == "none" and tacc(tacc(body, "type"), "kind") != "none":
                opt_typ = self._opt_type(tacc(body, "type"), node)
            coerced = False
            if opt_typ is not None:
                coerced = True
                for which in ("body", "orelse"):
                    side = body if which == "body" else orelse
                    if types_equal(tacc(side, "type"), opt_typ):
                        continue
                    if tacc(tacc(side, "type"), "kind") == "none":
                        raw = None
                    elif types_equal(tacc(side, "type"), tacc(opt_typ, "elem")):
                        raw = side
                    else:
                        coerced = False
                        break
                    saved = self.prelude
                    self.prelude = body_pre if which == "body" else orelse_pre
                    boxed = self._opt_box(raw, opt_typ, span)
                    pre = self.prelude
                    self.prelude = saved
                    if which == "body":
                        body, body_pre = boxed, pre
                    else:
                        orelse, orelse_pre = boxed, pre
            if not coerced:
                self.fail(node, "PS2004", "conditional expression across two types is not lowered")
        typ = tacc(body, "type")
        then_body = self._ifexp_branch(body_pre, body, span)
        else_body = self._ifexp_branch(orelse_pre, orelse, span)
        if tacc(typ, "kind") == "none":
            # None is not a register. The if still runs the taken operand.
            self.prelude.append(_if_node(cond, then_body, else_body, span))
            return _const_none(span)
        temp = self._temp("ifexp")
        tset(self.locals, temp, typ)
        then_body.append(_assign_node(temp, body, span))
        else_body.append(_assign_node(temp, orelse, span))
        self.prelude.append(_if_node(cond, then_body, else_body, span))
        return _name(temp, typ, span)

    def _ifexp_branch(
        self, prelude: list[dict[str, Any]], value: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if tacc(tacc(value, "type"), "kind") != "none":
            return list(prelude)
        body = list(prelude)
        if tacc(value, "kind") != "const":
            body.append(_expr_stmt_node(value, span))
        return body

    def _opt_boolop(
        self, node: ast.BoolOp, first: dict[str, Any], op_and: bool, span: dict[str, Any]
    ) -> dict[str, Any]:
        """`x and y` / `x or y` on a tagged optional.

        `x or y` with `y: T` unwraps to `T` (the value or the default), matching
        CPython. `x and y` and `x or <optional>` keep the tagged type: the
        deciding operand is already a tagged cell.
        """
        o_typ = tacc(first, "type")
        elem = tacc(o_typ, "elem")
        bool_t = {"kind": "bool"}
        o = self._temp("opt")
        tset(self.locals, o, o_typ)
        self.prelude.append(_assign_node(o, first, span))
        oname = _name(o, o_typ, span)
        cond = self._opt_truthy(oname, span)
        saved = self.prelude
        self.prelude = []
        right = self._bool_operand(node.values[1], as_cond=False)
        right_pre = self.prelude
        self.prelude = saved
        if tget(tacc(right, "type"), "optional") or tacc(tacc(right, "type"), "kind") == "none":
            if tget(tacc(right, "type"), "optional") and not types_equal(tacc(right, "type"), o_typ):
                self.fail(node, "PS2004", "and/or across two types is not lowered")
            if tacc(tacc(right, "type"), "kind") == "none":
                saved = self.prelude
                self.prelude = right_pre
                right = self._opt_box(None, o_typ, span)
                right_pre = self.prelude
                self.prelude = saved
            res = self._temp("opt")
            tset(self.locals, res, o_typ)
            self.prelude.append(_assign_node(res, oname, span))
            if not op_and:
                cond = _unary_node("not", cond, bool_t, span)
            self.prelude.append(_if_node(cond, [*right_pre, _assign_node(res, right, span)], [], span))
            return _name(res, o_typ, span)
        if not types_equal(tacc(right, "type"), elem):
            self.fail(node, "PS2004", "and/or across two types is not lowered")
        res = self._temp("opt")
        if op_and:
            saved = self.prelude
            self.prelude = right_pre
            boxed = self._opt_box(right, o_typ, span)
            then_body = self.prelude
            self.prelude = saved
            tset(self.locals, res, o_typ)
            self.prelude.append(_assign_node(res, oname, span))
            self.prelude.append(_if_node(cond, [*then_body, _assign_node(res, boxed, span)], [], span))
            return _name(res, o_typ, span)
        tset(self.locals, res, elem)
        val = _attr(oname, "_val", elem, span)
        self.prelude.append(
            _if_node(cond, [_assign_node(res, val, span)], [*right_pre, _assign_node(res, right, span)], span)
        )
        return _name(res, elem, span)

    def _joined(self, node: ast.JoinedStr, span: dict[str, Any]) -> dict[str, Any]:
        if any(
            isinstance(value, ast.FormattedValue) and (value.conversion != -1 or value.format_spec is not None)
            for value in node.values
        ):
            return self._joined_formatted(node, span)
        parts: list[dict[str, Any]] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(self._const(value, span_of(value, self.filename)))
                continue
            if isinstance(value, ast.FormattedValue):
                parts.append(self._as_str(self._expr(value.value), value))
                continue
            self.fail(value, "PS2002", "f-strings are not lowered")
        if self.function is None:
            folded = _const_str_join(parts, span)
            if folded is not None:
                return folded
        return _concat_str(parts, span)

    def _joined_formatted(self, node: ast.JoinedStr, span: dict[str, Any]) -> dict[str, Any]:
        # R11: rewrite the f-string as one `str.format`-grammar template plus
        # positional args, rendered by the R16 engine (`ps_str_format`, "dot"
        # style). Literal braces in the constants are re-escaped for the
        # runtime parse; `{x=}` debug fields keep their `x=` literal and arrive
        # as conversion 'r'.
        template: list[str] = []
        args: list[dict[str, Any]] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                template.append(value.value.replace("{", "{{").replace("}", "}}"))
                continue
            if isinstance(value, ast.FormattedValue):
                template.append(self._fstring_field(value, args))
                continue
            self.fail(value, "PS2002", "f-strings are not lowered")
        fmt = _const_of("".join(template), "str", span)
        expr = self._abi_call("builtins", "format", [fmt, *args], {"kind": "str"}, "ps_str_format", span)
        tset(expr, "format_style", "dot")
        return expr

    def _fstring_field(self, value: ast.FormattedValue, args: list[dict[str, Any]]) -> str:
        arg = self._expr(value.value)
        converted = False
        if tacc(tacc(arg, "type"), "kind") == "union" and value.format_spec is None:
            conv = -1 if value.conversion == -1 else value.conversion
            if conv in {-1, ord("s")}:
                args.append(self._union_str(arg, value, tacc(arg, "span")))
                converted = True
            elif conv == ord("r"):
                args.append(self._union_repr(arg, value, tacc(arg, "span")))
                converted = True
            elif conv != -1:
                self.fail(value, "PS2004", f"f-string formatting of {_show(tacc(arg, 'type'))} is not lowered")
        if not converted and tacc(tacc(arg, "type"), "kind") == "class" and value.conversion != -1:
            conv = chr(value.conversion)
            if conv not in "sra":
                self.fail(value, "PS2002", "f-string conversion is not lowered")
            if tget(tacc(arg, "type"), "name") == "Path":
                if conv == "s":
                    args.append(_builtin_call("str", [arg], {"kind": "str"}, tacc(arg, "span")))
                    converted = True
                else:
                    self.fail(value, "PS2004", f"f-string formatting of {_show(tacc(arg, 'type'))} is not lowered")
            else:
                # `{p!r}`/`{p!s}` stringify eagerly: the format engine cannot spell
                # a class, and `!r` on the spelled str would double-quote it.
                called = self._dunder_call(value, arg, "__repr__" if conv in "ra" else "__str__", [], tacc(arg, "span"))
                if called is None:
                    self.fail(value, "PS2004", f"f-string formatting of {_show(tacc(arg, 'type'))} is not lowered")
                args.append(called)
                converted = True
        elif tacc(tacc(arg, "type"), "kind") == "exc" and value.conversion != -1:
            conv = chr(value.conversion)
            if conv not in "sra":
                self.fail(value, "PS2002", "f-string conversion is not lowered")
            if conv == "s":
                args.append(_builtin_call("str", [arg], {"kind": "str"}, tacc(arg, "span")))
                converted = True
            else:
                self.fail(value, "PS2004", f"f-string formatting of {_show(tacc(arg, 'type'))} is not lowered")
        if not converted:
            if (
                tacc(tacc(arg, "type"), "kind") == "class"
                and tget(tacc(arg, "type"), "name") != "Path"
                and not tget(tacc(arg, "type"), "island")
            ):
                # The format resolution (decision 2026-11-23, O3a): a user
                # __format__ definer takes the spec (empty when the field
                # spells none); without one only the empty spec is the plain
                # str conversion.
                spec_text = "" if value.format_spec is None else self._fstring_spec_text(value.format_spec)
                cname = str(tget(tacc(arg, "type"), "name"))
                spec_span = span_of(value, self.filename)
                if self._definer(cname, "__format__") is not None:
                    called = self._dunder_call(value, arg, "__format__", [_const_str(spec_text, spec_span)], spec_span)
                    if called is not None:
                        args.append(called)
                        converted = True
                    else:
                        self.fail(value, "PS2004", f"f-string format spec on {cname} did not lower")
                elif spec_text == "":
                    called = self._dunder_call(value, arg, "__str__", [], spec_span)
                    if called is None:
                        called = self._dunder_call(value, arg, "__repr__", [], spec_span)
                    if called is not None:
                        args.append(called)
                        converted = True
                else:
                    self.fail(
                        value.format_spec,
                        "PS2004",
                        f"f-string format spec is not supported for {_show(tacc(arg, 'type'))}",
                    )
            if (
                tacc(tacc(arg, "type"), "kind") == "exc"
                or (tacc(tacc(arg, "type"), "kind") == "class" and tget(tacc(arg, "type"), "name") == "Path")
            ) and value.format_spec is not None:
                self.fail(
                    value.format_spec, "PS2004", f"f-string format spec is not supported for {_show(tacc(arg, 'type'))}"
                )
            if (
                not converted
                and tacc(tacc(arg, "type"), "kind") == "list"
                and not tget(tacc(arg, "type"), "set")
                and tacc(tacc(tacc(arg, "type"), "elem"), "kind") in {"class", "list"}
                and elementwise_reprable(tacc(tacc(arg, "type"), "elem"), self.classes)
                and value.format_spec is None
                and value.conversion in {-1, ord("s"), ord("r")}
            ):
                # A list of models interpolates as the elementwise repr
                # join (issue #1895): str() and repr() of a list are the
                # one spelling, so the field stringifies eagerly the way
                # the class dunders above do; a nested list element
                # recurses through the same rewrite.
                args.append(self._expr(elementwise_repr_ast(value.value)))
                converted = True
            if not converted:
                args.append(self._fstring_arg(arg, value))
        field = ["{", str(len(args) - 1)]
        if value.conversion != -1 and not converted:
            conv = chr(value.conversion)
            if conv not in "sra":
                self.fail(value, "PS2002", "f-string conversion is not lowered")
            field.append("!" + conv)
        if value.format_spec is not None and not converted:
            field.append(":")
            field.append(self._fstring_spec(value.format_spec, args))
        field.append("}")
        return "".join(field)

    def _fstring_spec_text(self, spec: ast.expr) -> str:
        """The literal text of a format spec, for the `__format__` call.

        A spec with nested fields fences (the value would need pinning
        across two calls); the plain literal spell passes through.
        """
        parts = spec.values if isinstance(spec, ast.JoinedStr) else [spec]
        out: list[str] = []
        for part in parts:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                out.append(part.value)
                continue
            self.fail(part, "PS2002", "nested f-string format fields are not lowered")
            raise AssertionError("unreachable")
        return "".join(out)

    def _fstring_spec(self, spec: ast.expr, args: list[dict[str, Any]]) -> str:
        parts = spec.values if isinstance(spec, ast.JoinedStr) else [spec]
        out: list[str] = []
        for part in parts:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                out.append(part.value)
                continue
            if isinstance(part, ast.FormattedValue) and part.conversion == -1 and part.format_spec is None:
                args.append(self._fstring_arg(self._expr(part.value), part))
                out.append("{" + str(len(args) - 1) + "}")
                continue
            self.fail(spec, "PS2002", "nested f-string format fields are not lowered")
        return "".join(out)

    def _fstring_arg(self, arg: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        kind = tacc(tacc(arg, "type"), "kind")
        # boxed:begin
        # An island call in a placeholder (issue #733): the trampoline can
        # return the str the island produced directly, so the `want` rides
        # on the same call instead of the opaque handle.
        if tget(tacc(arg, "type"), "island") and (
            tget(arg, "island_fn") is not None and not isinstance(tget(arg, "island_fn"), (str, int, bool, list))
        ):
            want = {"kind": "str"}
            self._island_validate_expect(node, want)
            tset(arg, "type", want)
            tset(tacc(arg, "island_fn"), "want", want)
            return arg
        # boxed:end
        if kind == "list":
            if tget(tacc(arg, "type"), "set"):
                self.fail(node, "PS2002", "f-string formatting of a set is not lowered")
            if tacc(tacc(tacc(arg, "type"), "elem"), "kind") not in {"int", "float", "str", "bytes"}:
                self.fail(node, "PS2002", "f-string formatting needs scalar list elements")
        elif kind == "dict":
            typ = tacc(arg, "type")
            if tacc(tacc(typ, "key"), "kind") not in {"int", "str"} or tacc(tacc(typ, "value"), "kind") not in {
                "int",
                "float",
                "str",
                "bytes",
            }:
                self.fail(node, "PS2002", "f-string formatting needs scalar dict keys and values")
        elif kind == "class":
            if tget(tacc(arg, "type"), "name") == "Path":
                return _builtin_call("str", [arg], {"kind": "str"}, tacc(arg, "span"))
            called = self._dunder_call(node, arg, "__str__", [], tacc(arg, "span"))
            if called is None:
                called = self._dunder_call(node, arg, "__repr__", [], tacc(arg, "span"))
            if called is None:
                self.fail(node, "PS2004", f"f-string formatting of {_show(tacc(arg, 'type'))} is not lowered")
            return called
        elif kind == "exc":
            return _builtin_call("str", [arg], {"kind": "str"}, tacc(arg, "span"))
        elif kind not in {"int", "float", "str", "bool", "bytes"}:
            self.fail(node, "PS2004", f"f-string formatting of {_show(tacc(arg, 'type'))} is not lowered")
        return arg

    def _as_str(self, expr: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        kind = tacc(tacc(expr, "type"), "kind")
        span = tacc(expr, "span")
        if kind == "str":
            return expr
        if tget(tacc(expr, "type"), "optional"):
            return self._str_of_opt(node, expr, span)
        if kind == "union":
            return self._union_str(expr, node, span)
        if kind in {"int", "float"}:
            return _builtin_call("str", [expr], {"kind": "str"}, span)
        if kind == "class" and tget(tacc(expr, "type"), "name") != "Path" and not tget(tacc(expr, "type"), "island"):
            # The format resolution (decision 2026-11-23, O3a): a bare
            # `{x}` field with no conversion is `format(x, "")`, so a user
            # __format__ definer answers before the str/repr order.
            cname = str(tget(tacc(expr, "type"), "name"))
            if self._definer(cname, "__format__") is not None:
                called = self._dunder_call(node, expr, "__format__", [_const_str("", span)], span)
                if called is not None:
                    return called
                self.fail(node, "PS2004", f"formatting {cname} through __format__ did not lower")
        if kind == "class":
            if tget(tacc(expr, "type"), "name") == "Path":
                return _builtin_call("str", [expr], {"kind": "str"}, span)
            dtname = str(tget(tacc(expr, "type"), "name"))
            # str() of the datetime family is the isoformat spelling - the
            # datetime with a space separator, the date and time exactly
            # (issue #1819). The classes are closed, so no user dunder can
            # answer first.
            if dtname == "DateTime":
                return self._abi_call("datetime", "str", [expr], {"kind": "str"}, "ps_dt_str", span)
            if dtname == "Date":
                return self._abi_call("datetime", "str", [expr], {"kind": "str"}, "ps_date_iso", span)
            if dtname == "Time":
                return self._abi_call("datetime", "str", [expr], {"kind": "str"}, "ps_tod_iso", span)
            if dtname == "TimeDelta":
                return self._abi_call("datetime", "str", [expr], {"kind": "str"}, "ps_td_str", span)
            if dtname == "TimeZone":
                return self._abi_call("datetime", "str", [expr], {"kind": "str"}, "ps_tz_str", span)
            called = self._dunder_call(node, expr, "__str__", [], span)
            if called is None:
                called = self._dunder_call(node, expr, "__repr__", [], span)
            if called is not None:
                return called
        if kind == "exc":
            return _builtin_call("str", [expr], {"kind": "str"}, span)
        # boxed:begin
        # An island call as the whole placeholder, `{digest(p)}` with no
        # conversion or spec (issue #733): same want-on-the-call rewrite as
        # `_fstring_arg`.
        if tget(tacc(expr, "type"), "island") and (
            tget(expr, "island_fn") is not None and not isinstance(tget(expr, "island_fn"), (str, int, bool, list))
        ):
            want = {"kind": "str"}
            self._island_validate_expect(node, want)
            tset(expr, "type", want)
            tset(tacc(expr, "island_fn"), "want", want)
            return expr
        # boxed:end
        if kind in {"list", "dict"}:
            ctype = tacc(expr, "type")
            if tget(ctype, "set"):
                self.fail(node, "PS2002", "formatting a set is not lowered")
            if (
                kind == "list"
                and tacc(tacc(ctype, "elem"), "kind") in {"class", "list"}
                and elementwise_reprable(tacc(ctype, "elem"), self.classes)
                and isinstance(node, ast.FormattedValue)
            ):
                # A list of models interpolates as the elementwise repr
                # join (issue #1895): str() and repr() of a list are the
                # one spelling, and a nested list element recurses
                # through the same rewrite.
                return self._expr(elementwise_repr_ast(node.value))
            if kind == "list":
                ok = tacc(tacc(ctype, "elem"), "kind") in {"int", "float", "str", "bytes"}
            else:
                ok = tacc(tacc(ctype, "key"), "kind") in {"int", "str"} and tacc(tacc(ctype, "value"), "kind") in {
                    "int",
                    "float",
                    "str",
                    "bytes",
                }
            if ok:
                # str() of a container is the repr spelling; the %r engine
                # renders it in one shot.
                fmt = _const_str("%r", span)
                out = self._abi_call("builtins", "format", [fmt, expr], {"kind": "str"}, "ps_str_format", span)
                tset(out, "format_style", "percent")
                return out
        self.fail(node, "PS2002", f"formatting {_show(tacc(expr, 'type'))} is not lowered")
        raise AssertionError("unreachable")

    def _str_around(self, elt: ast.expr) -> ast.Call:
        """The synthesized `str(<elt>)` call: the exception arg of a `%s`
        conversion rewrites through the ordinary str lowering, the exact
        machinery the source spelling uses."""

        tree = ast.copy_location(
            ast.Call(func=ast.Name(id="str", ctx=ast.Load()), args=[elt], keywords=[]),
            elt,
        )
        ast.fix_missing_locations(tree)
        return tree

    def _percent(self, node: ast.BinOp, span: dict[str, Any]) -> dict[str, Any]:
        fmt = self._expr(node.left)
        if tacc(tacc(fmt, "type"), "kind") != "str":
            self.fail(node, "PS2004", "% formatting needs a str left operand")
        elts = list(node.right.elts) if isinstance(node.right, ast.Tuple) else [node.right]
        args = [fmt]
        style = "percent"
        conversions = _percent_conversions(fmt)
        for position, elt in enumerate(elts):
            arg = self._expr(elt)
            kind = tacc(tacc(arg, "type"), "kind")
            if kind == "dict":
                t = tacc(arg, "type")
                if tacc(tacc(t, "key"), "kind") not in {"int", "str"} or tacc(tacc(t, "value"), "kind") not in {
                    "int",
                    "float",
                    "str",
                    "bytes",
                }:
                    self.fail(node, "PS2002", "% mapping needs scalar dict keys and values")
                if not isinstance(node.right, ast.Tuple):
                    style = "map"
            elif kind == "list":
                if tget(tacc(arg, "type"), "set"):
                    self.fail(node, "PS2002", "% formatting of a set is not lowered")
                if tacc(tacc(tacc(arg, "type"), "elem"), "kind") not in {"int", "float", "str", "bytes"}:
                    self.fail(node, "PS2002", "% formatting needs scalar list elements")
            elif kind == "exc" or (kind == "class" and tget(tacc(arg, "type"), "name") == "Path"):
                # `%s` of an exception or a Path is the str() of the value
                # exactly, and the str form consumed by `%s` is verbatim
                # text - the conversion the engine would apply is the
                # identity on a string, so the rewrite keeps the output
                # byte-exact (the pre-stringify trap only bites the
                # re-converting `%r`). Any other conversion, or a format
                # string the compiler cannot parse positionally, keeps the
                # honest fence.
                if (
                    conversions is not None
                    and len(conversions) == len(elts)
                    and conversions[position] == "s"
                    and style != "map"
                ):
                    arg = self._expr(self._str_around(elt))
                else:
                    self.fail(node, "PS2004", f"% formatting of {_show(tacc(arg, 'type'))} is not lowered")
            elif kind not in {"int", "float", "str", "bool", "bytes"}:
                self.fail(node, "PS2004", f"% formatting of {_show(tacc(arg, 'type'))} is not lowered")
            args.append(arg)
        expr = self._abi_call("builtins", "format", args, {"kind": "str"}, "ps_str_format", span)
        tset(expr, "format_style", style)
        return expr

    def _slice(self, node: ast.Subscript, span: dict[str, Any], expect: dict[str, Any] | None = None) -> dict[str, Any]:
        slc = node.slice
        assert isinstance(slc, ast.Slice)
        value = self._expr(node.value)
        kind = tacc(tacc(value, "type"), "kind")
        if kind == "list" and tget(tacc(value, "type"), "set"):
            self.fail(node, "PS2002", "a set has no subscript")
        if _nd_is_ndarray(tacc(value, "type")):
            return self._ndarray_slice(node, slc, value, span)
        if tget(tacc(value, "type"), "island"):
            # arr[1:3] on an island object: the slice object is built
            # island-side through builtins.slice and the read rides
            # operator.getitem - exact CPython semantics both steps.
            def bound(expr: ast.expr | None) -> dict[str, Any]:
                if expr is None:
                    return _const_none(span)
                return self._expr(expr)

            start_arg = bound(slc.lower)
            stop_arg = bound(slc.upper)
            step_arg = bound(slc.step)
            for arg in (start_arg, stop_arg, step_arg):
                self._island_check_arg(node, arg)
            slice_obj = self._island_module_invoke(node, "builtins", "slice", [start_arg, stop_arg, step_arg], span)
            return self._island_operator_invoke(node, "getitem", [value, slice_obj], span, expect)
        if kind not in {"str", "bytes", "list", "bytearray"}:
            self.fail(node, "PS2002", "slices are lowered for str, bytes, list, and bytearray")
        if self._slice_needs_object_pin(value, slc):
            value = self._pin_slice_object(value, span)
        start, has_start = self._slice_bound(slc.lower, span)
        stop, has_stop = self._slice_bound(slc.upper, span)
        step = self._slice_step(slc.step, span)
        start = self._pin_slice_int(start, span)
        stop = self._pin_slice_int(stop, span)
        step = self._pin_slice_int(step, span)
        # A bytes slice counts bytes; str counts code points (#1416). The
        # symbols are otherwise shape-identical, so the emit paths key on
        # the symbol, not on the value's type.
        # A bytearray slice copies through the same elem-generic seq op as
        # the list's - the result is a fresh bytearray, never a view (#2477).
        symbol = (
            "ps_seq_slice" if kind in {"list", "bytearray"} else ("ps_buf_slice" if kind == "bytes" else "ps_str_slice")
        )
        result = tacc(value, "type")
        if kind == "str":
            result = {"kind": "str"}
        elif kind == "bytes":
            result = {"kind": "bytes"}
        elif kind == "bytearray":
            result = {"kind": "bytearray"}
        return self._abi_call(
            "builtins",
            "slice",
            [value, start, stop, _const_int(has_start, span), _const_int(has_stop, span), step],
            result,
            symbol,
            span,
        )

    def _slice_bound(self, node: ast.expr | None, span: dict[str, Any]) -> tuple[dict[str, Any], int]:
        if node is None:
            return _const_int(0, span), 0
        expr = self._expr(node, {"kind": "int"})
        if tacc(tacc(expr, "type"), "kind") != "int":
            self.fail(node, "PS1003", "a slice bound is int")
        return expr, 1

    def _slice_step(self, node: ast.expr | None, span: dict[str, Any]) -> dict[str, Any]:
        """Any nonzero step lowers; the runtime walks backwards for step < 0.

        Step 0 is the runtime's ValueError. The step expression is one operand,
        so it runs once.
        """
        if node is None:
            return _const_int(1, span)
        expr = self._expr(node, {"kind": "int"})
        if tacc(tacc(expr, "type"), "kind") != "int":
            self.fail(node, "PS1003", "a slice step is int")
        return expr

    def _slice_needs_object_pin(self, value: dict[str, Any], slc: ast.Slice) -> bool:
        """A non-trivial object must run before a non-trivial slice bound."""
        if tacc(value, "kind") in {"const", "name"}:
            return False
        return any(
            part is not None and not isinstance(part, (ast.Constant, ast.Name))
            for part in (slc.lower, slc.upper, slc.step)
        )

    def _pin_slice_object(self, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Evaluate the sliced object before the pinned bounds it precedes."""
        typ = tacc(value, "type")
        temp = self._temp("slv")
        tset(self.locals, temp, typ)
        self.prelude.append(_assign_node(temp, value, span))
        return _name(temp, typ, span)

    def _pin_slice_int(self, expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Store a slice operand once. A module call emits its arguments twice."""
        if tacc(expr, "kind") in {"const", "name"}:
            return expr
        temp = self._temp("sl")
        tset(self.locals, temp, {"kind": "int"})
        self.prelude.append(_assign_node(temp, expr, span))
        return _name(temp, {"kind": "int"}, span)

    def _ndarray_subscript(
        self,
        node: ast.Subscript,
        value: dict[str, Any],
        index: dict[str, Any],
        span: dict[str, Any],
        expect: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """`arr[i]` and `arr[mask]` on an ndarray.

        An int index reads one element: the value is the element itself,
        the Python scalar numpy would return (an int for the integer
        dtypes, a float for the float dtypes). A bool array index selects
        the elements the mask marks, and the result is an array.
        """
        dtype = _nd_dtype_of(tacc(value, "type"))
        if _nd_is_ndarray(tacc(index, "type")):
            if _nd_dtype_of(tacc(index, "type")) != "bool":
                self.fail(node, "PS1003", "an ndarray index is an int or a bool array")
            # The boolean mask selects elements: the result is flat.
            out = {"kind": "class", "name": "ndarray", "label": f"ndarray[{_nd_dtype_of(tacc(value, 'type'))},1]"}
            return self._abi_call(
                "pyscriptc_ndarray",
                "boolean_index",
                [value, index],
                out,
                "ps_nd_boolean_index",
                span,
            )
        if tacc(tacc(index, "type"), "kind") != "int":
            self.fail(node, "PS1003", "an ndarray index is an int or a bool array")
        if dtype in {"int32", "int64"}:
            return self._abi_call(
                "pyscriptc_ndarray",
                "element",
                [value, index],
                {"kind": "int"},
                "ps_nd_element_i64",
                span,
            )
        return self._abi_call(
            "pyscriptc_ndarray",
            "element",
            [value, index],
            {"kind": "float"},
            "ps_nd_element",
            span,
        )

    def _ndarray_slice(
        self, node: ast.Subscript, slc: ast.Slice, value: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        """`arr[start:stop:step]` on an ndarray: the step slice. The
        negative step is not in the M1 subset and fences."""
        start, has_start = self._slice_bound(slc.lower, span)
        stop, has_stop = self._slice_bound(slc.upper, span)
        step = self._slice_step(slc.step, span)
        if tacc(step, "kind") == "const" and tget(step, "value") is not None and int(tacc(step, "value")) < 0:
            self.fail(node, "PS2001", "a negative slice step is not in the lowered subset of pyscriptc_ndarray")
        if (
            tacc(step, "kind") == "unary"
            and tget(step, "op") == "-"
            and tget(tget(step, "operand", {}), "kind") == "const"
        ):
            # The unary minus of a constant folds to a constant, so `a[::-1]`
            # is the negative step the fence above refuses.
            self.fail(node, "PS2001", "a negative slice step is not in the lowered subset of pyscriptc_ndarray")
        start = self._pin_slice_int(start, span)
        stop = self._pin_slice_int(stop, span)
        step = self._pin_slice_int(step, span)
        return self._abi_call(
            "pyscriptc_ndarray",
            "slice",
            [value, start, stop, _const_int(has_start, span), _const_int(has_stop, span), step],
            tacc(value, "type"),
            "ps_nd_slice",
            span,
        )
