"""Expression emission: the expression dispatch and the value forms (constants,
operators, containers, subscripts, attributes, closures).
"""

from __future__ import annotations

from typing import Any

from pyscriptc._irnode import F_NEGATED, P_BOOL
from pyscriptc.builtins import EXCEPTIONS
from pyscriptc.emit._ir import (
    _elem_size,
    _field_type,
    _fn_name,
    _fn_params,
    _fn_symbol,
    _has,
    _llvm_double,
    _llvm_type,
    _memory_type,
    _record,
    _return_type,
    _type_of,
)
from pyscriptc.emit.llvm._base import EmitterBase
from pyscriptc.errors import FitError, IRError
from pyscriptc.ir import fits_i64
from pyscriptc.tacc import tacc, tget
from pyscriptc.tirserde import dict_to_node, dict_to_type, node_to_dict


def dict_to_dict(value: Any) -> dict[str, Any]:
    """The dict IR one typed value spells, or the mapping itself when it is
    already a plain dict (`node_to_dict` narrowed to the record case).

    This is the transitional boundary of the mixin's migration (#829):
    expression-level reads go through the typed `_irnode` record, while the
    child paths that still speak dict IR (the sibling mixins' `emit_expr`
    consumers and the stub-spec tables) take the record's dict spelling
    back. Local to this module: `_stmts` carries its own copy, and the
    slices do not touch each other's files.
    """
    if isinstance(value, dict):
        return value
    out: Any = node_to_dict(value)
    return out


_ICMP = {"<": "slt", "<=": "sle", ">": "sgt", ">=": "sge", "==": "eq", "!=": "ne"}

_FOP = {"+": "fadd", "-": "fsub", "*": "fmul"}

_INT_HELPER = {
    "+": "iadd",
    "-": "isub",
    "*": "imul",
    "//": "floordiv",
    "%": "imod",
    "//nz": "floordivnz",
    "%nz": "imodnz",
    "<<": "ishl",
    ">>": "ishr",
}

_INT_INS = {"&": "and", "|": "or", "^": "xor"}

_FHELPER = {"/": "fdiv", "%": "fmod", "//": "ffloordiv", "**": "fpow"}


def _kind_of(node: Any) -> str:
    """The kind tag of a typed node, or of the plain dict the escape hatch
    kept whole (a call with payload keys the typed record has no slot for —
    print's `sep`/`end`, the island call's slots, sys.exit's `exitMessage`).

    The dict form is the documented escape hatch: `tirserde.dict_to_node`
    keeps such a call whole so the round trip stays lossless, so the typed
    record genuinely cannot carry its payload. Its `kind` still reads here,
    because the tag itself is the one shape both spellings agree on."""
    if isinstance(node, dict):
        kind: Any = tacc(node, "kind")
        return kind if isinstance(kind, str) else ""
    kind_tag: str = node.kind
    return kind_tag


def _type_dict_of(node: Any) -> dict[str, Any]:
    """The type dict a node's `T` record spells, for the `_llvm_type` family
    (the ABI helpers still read the dict spelling; the shape lives in the
    serializer round trip, never in a raw `["type"]` read here).

    A node with no type reads as the `any` leaf: the pointer-shaped ABI the
    old dict accessors assumed for a missing type key."""
    if isinstance(node, dict):
        t: Any = tget(node, "type")
        if t is None:
            out_any: dict[str, Any] = {"kind": "any"}
            return out_any
        return t
    t = node.type
    if t is None:
        out_any: dict[str, Any] = {"kind": "any"}
        return out_any
    out: Any = node_to_dict(t)
    return out


def _type_record(node: Any) -> Any:
    """The `T` record a node's type spells, or None when it carries none.

    The record is the typed shape: the kind tag, the element and value
    types and the class name all come off it, so the type dispatch never
    reads a raw `["kind"]` subscript (#829). A node the escape hatch kept
    whole (a call with payload keys the typed record has no slot for) has
    no record, so the dict spelling answers instead.
    """
    if isinstance(node, dict):
        t: Any = tget(node, "type")
        if t is None:
            return None
        return dict_to_type(t)
    return node.type


_FLIP = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}


def _int_float_operands(node: Any) -> tuple[Any, Any, bool] | None:
    """The int operand, the float operand and whether the int is on the left,
    when a compare is an int against a float. The lowerer spells the int side
    as an `int_to_float` cast of the int, so that cast marks the pair."""
    left, right = node.left, node.right
    # A child the serde keeps whole as a dict (the tuple-const compile-time
    # record) is never the int_to_float cast that marks the pair.
    left_kind = tget(left, "kind") if isinstance(left, dict) else left.kind
    right_kind = tget(right, "kind") if isinstance(right, dict) else right.kind
    left_op = tget(left, "op") if isinstance(left, dict) else getattr(left, "op", "")
    right_op = tget(right, "op") if isinstance(right, dict) else getattr(right, "op", "")
    if left_kind == "cast" and left_op == "int_to_float" and _type_kind_of(right) == "float":
        return left.value, right, True
    if right_kind == "cast" and right_op == "int_to_float" and _type_kind_of(left) == "float":
        return right.value, left, False
    return None


def _type_kind_of(node: Any) -> str:
    """The type kind of a typed node's `T` record (`any` when it has none)."""
    record: Any = _type_record(node)
    if record is None:
        return "any"
    kind: str = record.kind
    return kind


def _type_of_child(node: Any) -> dict[str, Any]:
    """The type dict of a typed child node, or of the plain dict the escape
    hatch kept whole (a call with payload keys the typed record has no slot
    for — print's `sep`/`end`, the island call's slots)."""
    return _type_dict_of(node)


class ExprsMixin(EmitterBase):
    def emit_expr(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        kind: str = _kind_of(node)
        if kind == "const":
            return self.emit_const(expr)
        if kind == "name":
            return self.load(node.id)
        if kind == "unary":
            operand = self.emit_expr(dict_to_dict(node.operand))
            tk: str = _type_kind_of(node)
            if node.op == "-" and tk == "int":
                return self.helper_call("ineg", "i64", [operand])
            if node.op == "-" and tk == "float":
                reg = self.tmp()
                self.line(f"{reg} = fneg double {operand}")
                return reg
            if node.op == "-" and tk == "class":
                mem = self._alloc_class("TimeDelta")
                self._abi_decl("ps_delta_neg", "void", ["ptr", "ptr"])
                self._call_void("ps_delta_neg", [f"ptr {operand}", f"ptr {mem}"])
                return mem
            if node.op == "not":
                reg = self.tmp()
                self.line(f"{reg} = xor i1 {operand}, true")
                return reg
            if node.op == "~" and tk == "int":
                reg = self.tmp()
                self.line(f"{reg} = xor i64 {operand}, -1")
                return reg
            raise IRError(f"cannot emit unary {node.op}")
        if kind == "binary":
            return self.emit_binary(
                expr, self.emit_expr(dict_to_dict(node.left)), self.emit_expr(dict_to_dict(node.right))
            )
        if kind == "compare":
            return self.emit_compare(expr)
        if kind == "call":
            return self.emit_call(expr)
        if kind == "tuple-const":
            return self.emit_tuple_const(expr)
        if kind == "list":
            return self.emit_list(expr)
        if kind == "dict":
            return self.emit_dict(expr)
        if kind == "subscript":
            return self.emit_subscript(expr)
        if kind == "attr":
            return self.emit_attr(expr)
        if kind == "cast":
            value = self.emit_expr(dict_to_dict(node.value))
            reg = self.tmp()
            self.line(f"{reg} = sitofp i64 {value} to double")
            return reg
        if kind == "contains":
            return self.emit_contains(expr)
        if kind == "closure":
            return self.emit_closure(expr)
        if kind == "excmake":
            # An exception constructor as a value (issue #1750): the record
            # is built eagerly, the same shape the raise emission makes, so
            # a stored or returned exception re-raises through the reraise
            # path with its identity and message intact.
            self.needed.add("exc")
            code = node.code if node.code is not None and node.code >= 0 else EXCEPTIONS[node.exc]
            if node.exc in {"ExceptionGroup", "BaseExceptionGroup"} and node.payload is not None:
                # An ExceptionGroup: the payload is the sub-exception list,
                # which the runtime copies into the record so a later
                # mutation of the constructor's argument cannot reach in.
                # (The same field carries a user exception class constructor's
                # instance record, discriminated by the exc name.)
                self._abi_decl("ps_exc_make_group", "ptr", ["i32", "i64", "ptr", "ptr"])
                mlen, mptr = "0", "null"
                if node.message is not None:
                    msg = self.emit_expr(dict_to_dict(node.message))
                    mlen, mptr = self._buf_parts(msg)
                items = self.emit_expr(dict_to_dict(node.payload))
                return self._call_ret(
                    "ptr", "ps_exc_make_group", [f"i32 {code}", f"i64 {mlen}", f"ptr {mptr}", f"ptr {items}"]
                )
            self._abi_decl("ps_exc_make", "ptr", ["i32", "i64", "ptr"])
            made = self._call_ret("ptr", "ps_exc_make", [f"i32 {code}", "i64 0", "ptr null"])
            if node.message is not None:
                msg = self.emit_expr(dict_to_dict(node.message))
                mlen, mptr = self._buf_parts(msg)
                made = self._call_ret("ptr", "ps_exc_make", [f"i32 {code}", f"i64 {mlen}", f"ptr {mptr}"])
            if node.payload is not None:
                # A user exception class constructor (issue #1750): the
                # instance record is the payload, the same sequence the
                # raise emission spells minus the raise — the class-call
                # path allocates the record and runs the user `__init__`,
                # so the custom fields are live before the record rides
                # the exception.
                self._abi_decl("ps_exc_set_payload", "void", ["ptr", "ptr"])
                instance = self.emit_call(dict_to_dict(node.payload))
                self._call_void("ps_exc_set_payload", [f"ptr {made}", f"ptr {instance}"])
            return made
        raise IRError(f"cannot emit expression {kind}")

    def emit_const(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        kind: str = _type_kind_of(node)
        # The const payload is the record's tagged `svalue` (the serializer's
        # `_const_value` rule): bool spells "true"/"false", none is absent,
        # everything else keeps its text.
        if node.ptag == P_BOOL:
            value: Any = node.svalue == "true"
        else:
            value = node.svalue
        if kind == "int":
            number = int(value)
            if not fits_i64(number):
                raise FitError(f"integer literal {value} does not fit in i64; refusing to truncate")
            return str(number)
        if kind == "bool":
            return "true" if value else "false"
        if kind == "float":
            return _llvm_double(float(value))
        if kind == "str":
            return self.string_value(value)
        if kind == "bytes":
            return self.string_value(value, binary=True)
        if kind == "none":
            # None has no runtime value in the subset; the one place a
            # none-typed operand flows into the emit is the island marshal
            # path, where kind code 0 carries no payload and the value
            # register is never read. Emit a dead zero for that slot.
            return "0"
        raise IRError(f"cannot emit constant of type {kind}")

    def emit_binary(self, expr: dict[str, Any], left: str, right: str) -> str:
        node: Any = dict_to_node(expr)
        kind: str = _type_kind_of(node)
        op: str = node.op
        if kind == "int":
            if op in _INT_INS:
                reg = self.tmp()
                self.line(f"{reg} = {_INT_INS[op]} i64 {left}, {right}")
                return reg
            return self.helper_call(_INT_HELPER[op], "i64", [left, right])
        if kind == "bool" and op in _INT_INS:
            reg = self.tmp()
            self.line(f"{reg} = {_INT_INS[op]} i1 {left}, {right}")
            return reg
        if kind == "float":
            if op in _FOP:
                reg = self.tmp()
                self.line(f"{reg} = {_FOP[op]} double {left}, {right}")
                return reg
            return self.helper_call(_FHELPER[op], "double", [left, right], arg_type="double")
        if kind in {"str", "bytes"} and op == "+":
            out = self.helper_call("strconcat", "%ps.str", [left, right], arg_type="%ps.str")
            # The consumption rule of the rc-word discipline: the concat
            # borrows both operands for the copy, so the references the
            # evaluation owned end here. Immortal constants no-op inside the
            # release, and each operand carries its own reference, so a
            # `s + s` pair balances the two reads it came from.
            self._abi_decl("ps_rt_str_release", "void", ["ptr"])
            for operand in (left, right):
                optr = self.tmp()
                self.line(f"{optr} = extractvalue %ps.str {operand}, 1")
                self.line(f"call void @ps_rt_str_release(ptr {optr})")
            return out
        if _type_kind_of(node.left) == "class":
            return self._emit_class_binary(expr, left, right)
        raise IRError(f"cannot emit {op} on {kind}")

    def _emit_str_slice_compare_fast(self, node: Any) -> str | None:
        """A `s[a:b] == other` step-1 compare without the slice copy.

        The pseudo runtime-ABI call carries the slice's object and bound
        arguments plus the other operand. `_emit_abi` therefore owns the
        same evaluation-reference consumption as the materializing call
        would, while the runtime compares the contiguous UTF-8 range in
        place. Only a literal step of one is admitted; every other shape
        keeps the copying path. The rewrite is intentionally asymmetric:
        the hot consumer shape has the slice on the left, and the
        right-side form keeps the existing path.
        """
        op: str = node.op
        if op not in {"==", "!="}:
            return None
        if _type_kind_of(node.left) != "str" or _type_kind_of(node.right) != "str":
            return None
        left: dict[str, Any] = dict_to_dict(node.left)
        if tacc(left, "kind") != "call" or tget(left, "symbol") != "ps_str_slice":
            return None
        args: list[dict[str, Any]] = tacc(left, "args")
        if len(args) != 6:
            return None
        step: dict[str, Any] = args[5]
        if tacc(step, "kind") != "const" or str(tacc(step, "value")) != "1":
            return None
        # The constant step has no evaluation effect; inspecting it is enough.
        values: list[str] = []
        for arg in args[:5]:
            values.append(self.emit_expr(arg))
        right_dict: dict[str, Any] = dict_to_dict(node.right)
        values.append(self.emit_expr(right_dict))
        call: dict[str, Any] = {
            "kind": "call",
            "callee": {"kind": "module", "module": "builtins", "name": "slice.eq"},
            "args": [*args[:5], right_dict],
            "type": {"kind": "bool"},
            "span": tget(left, "span"),
            "symbol": "ps_str_slice_eq",
        }
        out = self._emit_abi(call, values)
        if op == "==":
            return out
        inverse = self.tmp()
        self.line(f"{inverse} = xor i1 {out}, true")
        return inverse

    def emit_compare(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        left_kind: str = _type_kind_of(node.left)
        right_kind: str = _type_kind_of(node.right)
        op: str = node.op
        mixed = _int_float_operands(node)
        if mixed is not None:
            return self._emit_int_float_compare(node, op, *mixed)
        if left_kind == "none" or right_kind == "none":
            if op not in {"==", "!="}:
                raise IRError(f"cannot compare None with {op}")
            self._emit_none_side(node.left)
            self._emit_none_side(node.right)
            # None equals only None. A str, int, or other value is never None.
            same = left_kind == "none" and right_kind == "none"
            truth = same if op == "==" else not same
            reg = self.tmp()
            bit = "true" if truth else "false"
            self.line(f"{reg} = icmp eq i1 {bit}, true")
            return reg
        fast = self._emit_str_slice_compare_fast(node)
        if fast is not None:
            return fast
        left = self.emit_expr(dict_to_dict(node.left))
        right = self.emit_expr(dict_to_dict(node.right))
        kind = left_kind
        if op in {"is", "is not"}:
            out = self._emit_identity(op, kind, left, right)
            if kind in {"str", "bytes"}:
                self._release_str_value(left)
                self._release_str_value(right)
            return out
        reg = self.tmp()
        if kind in {"int", "bool"}:
            self.line(f"{reg} = icmp {_ICMP[op]} {'i64' if kind == 'int' else 'i1'} {left}, {right}")
            return reg
        if kind == "float":
            pred = {"==": "oeq", "!=": "une", "<": "olt", "<=": "ole", ">": "ogt", ">=": "oge"}[op]
            self.line(f"{reg} = fcmp {pred} double {left}, {right}")
            return reg
        if kind in {"str", "bytes"}:
            cmp = self._buf_cmp(left, right)
            pred = {"==": "eq", "!=": "ne", "<": "slt", "<=": "sle", ">": "sgt", ">=": "sge"}[op]
            self.line(f"{reg} = icmp {pred} i32 {cmp}, 0")
            # The compare borrows both buffers. The evaluation references
            # end here, exactly like the concat consumption rule above;
            # without the pair a slice feeding the compare leaks one backing
            # object per round (issue #2674).
            self._release_str_value(left)
            self._release_str_value(right)
            return reg
        if kind == "class":
            return self._emit_class_cmp(expr, left, right)
        raise IRError(f"cannot compare {kind}")

    def _emit_int_float_compare(self, node: Any, op: str, int_node: Any, float_node: Any, int_left: bool) -> str:
        """An int against a float, compared exactly the way CPython does.

        The lowerer widens the int side with `int_to_float`, which rounds
        past 2**53, so `2**53 + 1 == 2.0**53` would answer True. Here `g` is
        the widened int and `f` the float. When `g != f` the rounding is
        monotone, so the ordering of `a` and `f` is the ordering of `g` and
        `f` (an equality is False). When `g == f` the two values are within
        one rounding step: the float is then integral, and an int64 compare
        against `fptosi(f)` decides it. A float at or past 2**63 sits above
        every int64. NaN compares unordered, so `!=` is the only True.
        """
        if int_left:
            a = self.emit_expr(dict_to_dict(int_node))
            f = self.emit_expr(dict_to_dict(float_node))
            cmp_op = op
        else:
            f = self.emit_expr(dict_to_dict(float_node))
            a = self.emit_expr(dict_to_dict(int_node))
            cmp_op = _FLIP.get(op, op)
        g = self.tmp()
        self.line(f"{g} = sitofp i64 {a} to double")
        ne = self.tmp()
        self.line(f"{ne} = fcmp une double {f}, {g}")
        if cmp_op in {"<", "<="}:
            ne_out = self.tmp()
            self.line(f"{ne_out} = fcmp olt double {g}, {f}")
        elif cmp_op in {">", ">="}:
            ne_out = self.tmp()
            self.line(f"{ne_out} = fcmp ogt double {g}, {f}")
        else:
            ne_out = "true" if cmp_op == "!=" else "false"
        lo = self.tmp()
        self.line(f"{lo} = fcmp oge double {f}, 0xC3E0000000000000")
        hi = self.tmp()
        self.line(f"{hi} = fcmp olt double {f}, 0x43E0000000000000")
        inr = self.tmp()
        self.line(f"{inr} = and i1 {lo}, {hi}")
        safe = self.tmp()
        self.line(f"{safe} = select i1 {inr}, double {f}, double 0.0")
        truncated = self.tmp()
        self.line(f"{truncated} = fptosi double {safe} to i64")
        tie = self.tmp()
        self.line(f"{tie} = icmp {_ICMP[cmp_op]} i64 {a}, {truncated}")
        above = "true" if cmp_op in {"<", "<=", "!="} else "false"
        tie_out = self.tmp()
        self.line(f"{tie_out} = select i1 {inr}, i1 {tie}, i1 {above}")
        reg = self.tmp()
        self.line(f"{reg} = select i1 {ne}, i1 {ne_out}, i1 {tie_out}")
        return reg

    def _emit_identity(self, op: str, kind: str, left: str, right: str) -> str:
        """`is`/`is not`: pointer identity for heap values, backing-pointer
        identity for str/bytes. Scalar kinds never reach here (the lowerer
        emits plain ==/!= for them)."""
        pred = "eq" if op == "is" else "ne"
        reg = self.tmp()
        if kind in {"str", "bytes"}:
            left_ptr = self.tmp()
            right_ptr = self.tmp()
            self.line(f"{left_ptr} = extractvalue %ps.str {left}, 1")
            self.line(f"{right_ptr} = extractvalue %ps.str {right}, 1")
            self.line(f"{reg} = icmp {pred} ptr {left_ptr}, {right_ptr}")
            return reg
        if kind in {"list", "dict", "class", "exc", "bytearray"}:
            self.line(f"{reg} = icmp {pred} ptr {left}, {right}")
            return reg
        raise IRError(f"cannot compare {kind} identity")

    def _emit_none_side(self, node: Any) -> None:
        """Emit a call that returns None. A None constant or a None local is not a register."""
        if _type_kind_of(node) != "none":
            self.emit_expr(dict_to_dict(node))
            return
        if node.kind == "const" or node.kind == "name":
            return
        self.emit_expr(dict_to_dict(node))

    def emit_tuple_const(self, expr: dict[str, Any]) -> str:
        """Materialize a compile-time tuple constant where the enclosing value is emitted."""
        typ: dict[str, Any] = tacc(expr, "type")
        class_name: str = tacc(typ, "name")
        reg = self._alloc_class(class_name)
        for index, elem in enumerate(tacc(expr, "elems")):
            value = self.emit_expr(elem)
            field = self._field(class_name, f"_{index}")
            slot = self._field_ptr(class_name, reg, field)
            field_type: dict[str, Any] = _field_type(field)
            field_kind: str = dict_to_type(field_type).kind
            if field_kind == "none":
                self.line(f"store i8 0, ptr {slot}")
                continue
            if field_kind in {"str", "bytes"}:
                length = self.tmp()
                ptr = self.tmp()
                self.line(f"{length} = extractvalue %ps.str {value}, 0")
                self.line(f"{ptr} = extractvalue %ps.str {value}, 1")
                len_ptr = self.tmp()
                data_ptr = self.tmp()
                self.line(f"{len_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 0")
                self.line(f"store i64 {length}, ptr {len_ptr}")
                self.line(f"{data_ptr} = getelementptr %ps.buf, ptr {slot}, i32 0, i32 1")
                self.line(f"store ptr {ptr}, ptr {data_ptr}")
                continue
            self.line(f"store {_llvm_type(field_type)} {value}, ptr {slot}")
        return reg

    def emit_list(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        self.needed.add("seq")
        elem: dict[str, Any] = tacc(_type_dict_of(node), "elem")
        values = [self.emit_expr(dict_to_dict(item)) for item in node.elems or []]
        reg = self._call_ret("ptr", "ps_seq_new", [f"i64 {_elem_size(elem)}", f"i64 {len(values)}"])
        for index, value in enumerate(values):
            slot = self._own_stash_cell(elem, value)
            if self._type_kind(elem) in {"str", "bytes"}:
                self.line(f"call void @ps_seq_set_str(ptr {reg}, i64 {index}, ptr {slot})")
                self._release_str_value(value)
            else:
                self.line(f"call void @ps_seq_set(ptr {reg}, i64 {index}, ptr {slot})")
        return reg

    def emit_dict(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        self.needed.add("map")
        typ: dict[str, Any] = _type_dict_of(node)
        key_t: dict[str, Any] = tacc(typ, "key")
        val_t: dict[str, Any] = tacc(typ, "value")
        key_kind = self._map_key_kind(key_t)
        stored = [
            (self.emit_expr(dict_to_dict(pair.key)), self.emit_expr(dict_to_dict(pair.value)))
            for pair in node.pairs or []
        ]
        reg = self._call_ret(
            "ptr",
            "ps_map_new",
            [
                f"i32 {key_kind}",
                f"i64 {_elem_size(key_t)}",
                f"i64 {_elem_size(val_t)}",
                f"i64 {len(stored)}",
            ],
        )
        for key_v, val_v in stored:
            key = self._own_map_key(key_t, key_v)
            value = self._own_stash_cell(val_t, val_v)
            if self._type_kind(key_t) in {"str", "bytes"} or self._type_kind(val_t) in {"str", "bytes"}:
                self.line(f"call void @ps_map_put_owning(ptr {reg}, ptr {key}, ptr {value})")
            else:
                self.line(f"call void @ps_map_put(ptr {reg}, ptr {key}, ptr {value})")
            if self._type_kind(key_t) in {"str", "bytes"}:
                self._release_str_value(key_v)
            if self._type_kind(val_t) in {"str", "bytes"}:
                self._release_str_value(val_v)
        return reg

    def _seq_scalar_fast_get(self, seq: str, index: str, elem: dict[str, Any]) -> str | None:
        """An inline scalar list read: bounds-checked, negative-index exact.

        `ps_seq_get` is a correct but opaque runtime call. Numeric loops pay
        that call once per element read although the sequence layout is the
        fixed rc/len/elem/data header. Keep the runtime discipline here:
        normalize a negative index, raise the same list IndexError through
        the sequence unit, then load the scalar cell directly. Only flat scalar
        elements take this lane; str and object cells keep the runtime copy.
        """
        kind: str = tacc(elem, "kind")
        if kind not in {"int", "float", "bool"}:
            return None
        mem = _memory_type(elem)
        len_ptr = self.tmp()
        self.line(f"{len_ptr} = getelementptr i8, ptr {seq}, i64 8")
        length = self.tmp()
        self.line(f"{length} = load i64, ptr {len_ptr}")
        negative = self.tmp()
        self.line(f"{negative} = icmp slt i64 {index}, 0")
        adjustment = self.tmp()
        self.line(f"{adjustment} = select i1 {negative}, i64 {length}, i64 0")
        normalized = self.tmp()
        self.line(f"{normalized} = add i64 {index}, {adjustment}")
        inbounds = self.tmp()
        self.line(f"{inbounds} = icmp ult i64 {normalized}, {length}")
        bad = self.fresh("seq.index.bad")
        good = self.fresh("seq.index.ok")
        self.line(f"br i1 {inbounds}, label %{good}, label %{bad}")
        self.terminated = 1
        self.block(bad)
        self.line("call void @ps_seq_index_error() noreturn")
        self.line("unreachable")
        self.terminated = 1
        self.block(good)
        data_slot = self.tmp()
        self.line(f"{data_slot} = getelementptr i8, ptr {seq}, i64 24")
        data = self.tmp()
        self.line(f"{data} = load ptr, ptr {data_slot}")
        cell = self.tmp()
        self.line(f"{cell} = getelementptr {mem}, ptr {data}, i64 {normalized}")
        value = self.tmp()
        self.line(f"{value} = load {mem}, ptr {cell}")
        return value

    def _seq_scalar_fast_set(self, seq: str, index: str, value: str, elem: dict[str, Any], value_kind: str) -> bool:
        """An inline scalar list write, with the membership index preserved.

        The write has the same fixed-layout fast lane as the read, but a
        mutation must keep the #382 membership index honest. Most numeric
        lists never build that index, so test the cached slot in line and
        pay the invalidation call only when the index exists.
        """
        kind: str = tacc(elem, "kind")
        if kind not in {"int", "float", "bool"} or kind != value_kind:
            return False
        mem = _memory_type(elem)
        len_ptr = self.tmp()
        self.line(f"{len_ptr} = getelementptr i8, ptr {seq}, i64 8")
        length = self.tmp()
        self.line(f"{length} = load i64, ptr {len_ptr}")
        negative = self.tmp()
        self.line(f"{negative} = icmp slt i64 {index}, 0")
        adjustment = self.tmp()
        self.line(f"{adjustment} = select i1 {negative}, i64 {length}, i64 0")
        normalized = self.tmp()
        self.line(f"{normalized} = add i64 {index}, {adjustment}")
        inbounds = self.tmp()
        self.line(f"{inbounds} = icmp ult i64 {normalized}, {length}")
        bad = self.fresh("seq.set.bad")
        good = self.fresh("seq.set.ok")
        invalidate = self.fresh("seq.set.invalidate")
        done = self.fresh("seq.set.done")
        self.line(f"br i1 {inbounds}, label %{good}, label %{bad}")
        self.terminated = 1
        self.block(bad)
        self.line("call void @ps_seq_index_error() noreturn")
        self.line("unreachable")
        self.terminated = 1
        self.block(good)
        data_slot = self.tmp()
        self.line(f"{data_slot} = getelementptr i8, ptr {seq}, i64 24")
        data = self.tmp()
        self.line(f"{data} = load ptr, ptr {data_slot}")
        cell = self.tmp()
        self.line(f"{cell} = getelementptr {mem}, ptr {data}, i64 {normalized}")
        self.line(f"store {mem} {value}, ptr {cell}")
        idx_slot = self.tmp()
        self.line(f"{idx_slot} = getelementptr i8, ptr {seq}, i64 40")
        idx = self.tmp()
        self.line(f"{idx} = load ptr, ptr {idx_slot}")
        has_idx = self.tmp()
        self.line(f"{has_idx} = icmp ne ptr {idx}, null")
        self.line(f"br i1 {has_idx}, label %{invalidate}, label %{done}")
        self.terminated = 1
        self.block(invalidate)
        self._abi_decl("ps_seq_index_invalidate", "void", ["ptr"])
        self.line(f"call void @ps_seq_index_invalidate(ptr {seq})")
        self.line(f"br label %{done}")
        self.terminated = 1
        self.block(done)
        return True

    def emit_subscript(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        value = self.emit_expr(dict_to_dict(node.value))
        index = self.emit_expr(dict_to_dict(node.index))
        vt: dict[str, Any] = _type_dict_of(node.value)
        # The container's type reads through the typed `T` record: the kind
        # tag and the element/value types come off the record, so the
        # dispatch never reads a raw `["kind"]` subscript (#829).
        vt_t: Any = dict_to_type(vt)
        kind: str = vt_t.kind
        out_t: dict[str, Any] = _type_dict_of(node)
        if kind == "list":
            slot: dict[str, Any] = tacc(vt, "elem")
            self.needed.add("seq")
            fast = self._seq_scalar_fast_get(value, index, slot)
            if fast is not None:
                return fast
            out = self._alloca(_memory_type(out_t))
            self.line(f"call void @ps_seq_get(ptr {value}, i64 {index}, ptr {out})")
            return self._widen_cell(out_t, out, slot if vt_t.elem is not None and vt_t.elem.kind == "any" else None)
        if kind == "dict":
            slot = tacc(vt, "value")
            self.needed.add("map")
            key_t = _type_dict_of(node.index)
            key = self._stash_map_key(key_t, index)
            out = self._alloca(_memory_type(out_t))
            self.line(f"call void @ps_map_get(ptr {value}, ptr {key}, ptr {out})")
            if self._type_kind(key_t) in {"str", "bytes"}:
                self._release_str_value(index)
            return self._widen_cell(out_t, out, slot if vt_t.value is not None and vt_t.value.kind == "any" else None)
        if kind == "str":
            self.needed.add("str")
            length, ptr = self._buf_parts(value)
            self._abi_decl("ps_str_get", "void", ["i64", "ptr", "i64", "ptr"])
            out = self._buf_out("ps_str_get", [f"i64 {length}", f"ptr {ptr}", f"i64 {index}"])
            self._release_str_value(value)
            return out
        if kind == "bytes":
            self.needed.add("str")
            length, ptr = self._buf_parts(value)
            out = self._call_ret("i64", "ps_buf_at", [f"i64 {length}", f"ptr {ptr}", f"i64 {index}"])
            self._release_str_value(value)
            return out
        if kind == "bytearray":
            # The packed byte read (issue #2477): the runtime op carries the
            # normalization and bounds, the byte widens into the int lane.
            self.needed.add("seq")
            self._abi_decl("ps_ba_get", "i64", ["ptr", "i64"])
            return self._call_ret("i64", "ps_ba_get", [f"ptr {value}", f"i64 {index}"])
        if kind == "class" and tget(vt, "name") == "Deque":
            out = self._alloca(_memory_type(out_t))
            self._abi_decl("ps_deque_get", "void", ["ptr", "i64", "ptr"])
            self._call_void("ps_deque_get", [f"ptr {value}", f"i64 {index}", f"ptr {out}"])
            return self._widen_cell(out_t, out)
        raise IRError(f"cannot index {kind}")

    def emit_attr(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        vt: dict[str, Any] = _type_dict_of(node.value)
        # The class name and the kind tag come off the typed `T` record
        # (#829): the dispatch never reads a raw `["kind"]` subscript.
        vt_t: Any = dict_to_type(vt)
        if vt_t.kind == "exc":
            # `except C as e` over a user exception class (issue #448): the
            # custom fields ride the record's payload, the class instance the
            # raise site built. Read the field at the class's static offset.
            bound: str = vt_t.name
            if bound == "":
                raise IRError(f"exception has no attribute {node.name}")
            self._abi_decl("ps_exc_payload", "ptr", ["ptr"])
            record = self._call_ret("ptr", "ps_exc_payload", [f"ptr {self.emit_expr(dict_to_dict(node.value))}"])
            field = self._field(bound, node.name)
            slot = self._field_ptr(bound, record, field)
            return self._widen_cell(_field_type(field), slot)
        obj = self.emit_expr(dict_to_dict(node.value))
        field = self._field(vt_t.name, node.name)
        slot = self._field_ptr(vt_t.name, obj, field)
        return self._widen_cell(_field_type(field), slot)

    def emit_contains(self, expr: dict[str, Any]) -> str:
        node: Any = dict_to_node(expr)
        needle = self.emit_expr(dict_to_dict(node.needle))
        hay = self.emit_expr(dict_to_dict(node.hay))
        ht: dict[str, Any] = _type_dict_of(node.hay)
        # The container's type reads through the typed `T` record: the kind
        # tag and the element type come off the record (#829).
        ht_t: Any = dict_to_type(ht)
        hay_kind: str = ht_t.kind
        if hay_kind in {"str", "bytes"}:
            self.needed.add("str")
            hay_len, hay_ptr = self._buf_parts(hay)
            needle_len, needle_ptr = self._buf_parts(needle)
            found = self._call_ret(
                "i64", "ps_str_find", [f"i64 {hay_len}", f"ptr {hay_ptr}", f"i64 {needle_len}", f"ptr {needle_ptr}"]
            )
            flag = self.tmp()
            self.line(f"{flag} = icmp sge i64 {found}, 0")
        elif hay_kind == "list":
            self.needed.add("seq")
            elem: str = ht_t.elem.kind if ht_t.elem is not None else "any"
            if elem == "int":
                flag = self._call_ret("i32", "ps_seq_has_i64", [f"ptr {hay}", f"i64 {needle}"])
            elif elem == "float":
                flag = self._call_ret("i32", "ps_seq_has_f64", [f"ptr {hay}", f"double {needle}"])
            else:
                length, ptr = self._buf_parts(needle)
                flag = self._call_ret("i32", "ps_seq_has_buf", [f"ptr {hay}", f"i64 {length}", f"ptr {ptr}"])
            bit = self.tmp()
            self.line(f"{bit} = icmp ne i32 {flag}, 0")
            flag = bit
        elif hay_kind == "dict":
            self.needed.add("map")
            key = self._stash_map_key(_type_dict_of(node.needle), needle)
            raw = self._call_ret("i32", "ps_map_has", [f"ptr {hay}", f"ptr {key}"])
            flag = self.tmp()
            self.line(f"{flag} = icmp ne i32 {raw}, 0")
        else:
            raise IRError(f"cannot emit containment for {hay_kind}")
        needle_t = _type_dict_of(node.needle)
        needle_counted = self._type_kind(needle_t) in {"str", "bytes"}
        if hay_kind in {"str", "bytes"}:
            self._release_str_value(hay)
            if needle_counted:
                self._release_str_value(needle)
        elif hay_kind == "list" and needle_counted:
            self._release_str_value(needle)
        elif hay_kind == "dict" and needle_counted:
            self._release_str_value(needle)
        if not (node.flags & F_NEGATED):
            return flag
        reg = self.tmp()
        self.line(f"{reg} = xor i1 {flag}, true")
        return reg

    def emit_closure(self, expr: dict[str, Any]) -> str:
        """A callable value: a heap cell of {implementation, env}.

        Pair and env are `ps_alloc`'d so a callable returned or stored
        outlives its frame. Env-first functions (nested defs, lambdas) are
        their own entry point; a plain function gets a lazy `name.clo`
        wrapper that drops the env; a `stub` spec gets a synthesized
        env-first `functools.partial` shim. Env items either name a local
        (its storage pointer is packed) or carry an `init` expression (its
        value goes into a fresh heap cell).
        """
        node: Any = dict_to_node(expr)
        if node.stub is not None:
            impl = self._partial_symbol(node_to_dict(node.stub))
        elif node.thread_stub is not None:
            impl = self._thread_symbol(node_to_dict(node.thread_stub))
        else:
            fn = _record(self.functions, node.name)
            fn_name = _fn_name(fn)
            fn_sym = _fn_symbol(fn_name)
            if _has(fn, "env"):
                impl = fn_sym
            else:
                impl = f"{fn_sym}.clo"
                self.clo_wrappers.add(fn_name)
        items: list[Any] = node.env or []
        if not items:
            env = "null"
        else:
            self.needed.add("alloc")
            env = self._call_ret("ptr", "ps_alloc", [f"i64 {8 * len(items)}"])
            for index, item in enumerate(items):
                if item.init is not None:
                    cell = self._heap_cell(_type_dict_of(item), self.emit_expr(dict_to_dict(item.init)))
                else:
                    cell = self.slots[item.name][0]
                dest = env if index == 0 else self.tmp()
                if index != 0:
                    self.line(f"{dest} = getelementptr ptr, ptr {env}, i64 {index}")
                self.line(f"store ptr {cell}, ptr {dest}")
        self.needed.add("alloc")
        pair = self._call_ret("ptr", "ps_alloc", ["i64 16"])
        self.line(f"store ptr @{impl}, ptr {pair}")
        env_ptr = self.tmp()
        self.line(f"{env_ptr} = getelementptr ptr, ptr {pair}, i64 1")
        self.line(f"store ptr {env}, ptr {env_ptr}")
        return pair

    def emit_value_call(self, expr: dict[str, Any], values: list[str]) -> str:
        """Indirect call through a callable cell: load {impl, env}, call env-first."""
        node: Any = dict_to_node(expr)
        # A call with payload keys the typed record has no slot for (print's
        # `sep`/`end`, the island call's slots, sys.exit's `exitMessage`)
        # stays a plain dict here (tirserde keeps it whole so the round trip
        # is lossless); its callee then reads as a dict whose target key is
        # `target`, and its own type reads through the dict escape of
        # `_type_of_child`.
        callee: Any = node.callee
        if isinstance(callee, dict):
            target: Any = tacc(callee, "target")
        else:
            target = callee.target_node
        pair = self.emit_expr(dict_to_dict(target))
        impl = self._load("ptr", pair)
        env_ptr = self.tmp()
        self.line(f"{env_ptr} = getelementptr ptr, ptr {pair}, i64 1")
        env = self._load("ptr", env_ptr)
        args = [f"ptr {env}"]
        args.extend(
            f"{_llvm_type(_type_of_child(arg))} {value}" for arg, value in zip(node.args or [], values, strict=True)
        )
        ret = _llvm_type(_type_dict_of(node))
        if ret == "void":
            self.line(f"call void {impl}({', '.join(args)})")
            return ""
        reg = self.tmp()
        self.line(f"{reg} = call {ret} {impl}({', '.join(args)})")
        return reg

    def call_function(self, fn: dict[str, Any], values: list[str]) -> str:
        ret = _llvm_type(_return_type(fn))
        params = _fn_params(fn)
        # Parameter passing is a new owned reference for the callee; the
        # caller keeps and then ends the reference its argument evaluation
        # owned. The pair straddles the call, so the callee can neither
        # use-after-free its parameter nor inherit the caller's reference.
        counted: list[str] = []
        for param, value in zip(params, values, strict=True):
            if self._type_kind(_type_of(param)) in {"str", "bytes"}:
                counted.append(value)
                self._retain_str_value(value)
        rendered = ", ".join(
            f"{_llvm_type(_type_of(param))} {value}" for param, value in zip(params, values, strict=True)
        )
        symbol = _fn_symbol(_fn_name(fn))
        if ret == "void":
            self.line(f"call void @{symbol}({rendered})")
        else:
            reg = self.tmp()
            self.line(f"{reg} = call {ret} @{symbol}({rendered})")
        for value in counted:
            self._release_str_value(value)
        if ret == "void":
            return ""
        return reg
