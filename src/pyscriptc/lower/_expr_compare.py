"""Compare and optional-equality lowering, split verbatim from `lower._expr`.

`ExprCompareMixin` holds the compare family: `_compare`, the two-operand
`_compare_values`, identity (`is` / `is not`), compare chains, the sequence,
dict and tuple equality loops, membership (`in` / `not in`), and the
optional-aware equality paths (`_opt_compare`, `_opt_opt_eq`). The
module-level node builders the family spells with (`_compare_node`,
`_unary_node`, `_cast_node`, `_contains_node`, `_subscript_node`,
`_assign_node`, `_attr_node`, `_if_node`, `_while_node`, `_expr_stmt_node`,
plus `_mk_span`/`_mk_type`/`dict_to_span_local` and the `_NUMERIC` table)
moved with it, so nothing here back-imports `lower._expr`. `ExprMixin`
composes it the way `CallsMixin` composes `CallAttrMixin`, so every method
stays reachable as `self._compare(...)` and friends. Every body below is the
code that lived in `lower._expr`, unchanged: the IR and diagnostics are
byte-identical.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.errors import span_of
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import (
    _CMP,
    _SCALAR,
    _attr,
    _binary_int,
    _carries_union,
    _compare,
    _const_bool,
    _const_int,
    _empty_display_text,
    _len_call,
    _name,
    _op_text,
    _plain_const_kind,
)
from pyscriptc.lower._ndarray import _is_ndarray as _nd_is_ndarray
from pyscriptc.lower._ndarray import _ndarray_compare
from pyscriptc.stdmore import COMPARE_CLASSES
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type


class ExprCompareMixin:
    def _compare(self, node: ast.Compare, span: dict[str, Any]) -> dict[str, Any]:
        if len(node.ops) != 1 or len(node.comparators) != 1:
            return self._compare_chain(node, span)
        if isinstance(node.ops[0], (ast.In, ast.NotIn)):
            return self._contains(node, span, isinstance(node.ops[0], ast.NotIn))
        if isinstance(node.ops[0], (ast.Is, ast.IsNot)):
            return self._is_none(node, span, isinstance(node.ops[0], ast.IsNot))
        op = _CMP.get(type(node.ops[0]))
        if op is None:
            self.fail(node, "PS2004", f"{_op_text(node.ops[0])} is not lowered")
        if _is_empty_display(node.left) and not _is_empty_display(node.comparators[0]):
            # An empty display has no effects, so it may lower second.
            right = self._expr(node.comparators[0])
            left = self._empty_display_like(node.left, right, span) or self._expr(node.left)
        elif isinstance(node.left, ast.Tuple) and not isinstance(node.comparators[0], ast.Tuple):
            # A tuple literal on the left of a variadic tuple (issue #2014):
            # the list representation is the shape the comparison means, so
            # the non-literal side lowers first and the literal follows.
            right = self._expr(node.comparators[0])
            left_expect = tacc(right, "type") if tacc(tacc(right, "type"), "kind") == "list" else None
            left = self._expr(node.left, left_expect)
        else:
            left = self._expr(node.left)
            if tacc(tacc(left, "type"), "kind") == "class" and not tget(
                self.classes.get(tget(tacc(left, "type"), "name", ""), {}), "synthetic"
            ):
                left = self._pin_strict(left, self.prelude, span)
            right_expect = {"kind": "dynval"} if tacc(tacc(left, "type"), "kind") == "dynval" else None
            if (
                right_expect is None
                and tacc(tacc(left, "type"), "kind") == "list"
                and isinstance(node.comparators[0], ast.Tuple)
            ):
                # The mirror shape on the right (issue #2014): the literal
                # carries the homogeneous sequence the list means.
                right_expect = tacc(left, "type")
            right = self._empty_display_like(node.comparators[0], left, span) or self._expr(
                node.comparators[0], right_expect
            )
        if tget(tacc(left, "type"), "island") or tget(tacc(right, "type"), "island"):
            # An island operand (numpy arrays the showcase): the comparison
            # runs island-side through the operator module, reproducing
            # CPython dispatch exactly - elementwise array answers included.
            fname = {
                "<": "lt",
                "<=": "le",
                "==": "eq",
                "!=": "ne",
                ">": "gt",
                ">=": "ge",
            }.get(op)
            if fname is None:
                self.fail(node, "PS2004", f"{op} on island objects is not lowered")
            self._island_check_arg(node, left)
            self._island_check_arg(node, right)
            return self._island_operator_invoke(node, fname, [left, right], span)
        return self._compare_values(node, op, left, right, span)

    def _empty_display_like(
        self, display: ast.expr, like: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """`xs == []` and `d == {}`: an empty display takes the other side's type.

        CPython needs no annotation for an empty display in a comparison, and
        the value's type is the other operand's, so the display is lowered
        with that type as its expectation. A display that is not empty, or
        whose other side is not a plain list or dict, returns None so the
        caller lowers the node the usual way.
        """
        typ = tacc(like, "type")
        if tget(typ, "optional") or tget(typ, "set"):
            return None
        if isinstance(display, ast.List) and not display.elts and tacc(typ, "kind") in {"list", "dynval"}:
            return self._list(display, span, typ)
        if isinstance(display, ast.Dict) and not display.keys and tacc(typ, "kind") in {"dict", "dynval"}:
            return self._dict(display, span, typ)
        return None

    def _union_pair_compatible(self, left_type: dict[str, Any], right_type: dict[str, Any]) -> bool:
        """Whether two union arm types can compare equal in the lowered rules."""
        if types_equal(left_type, right_type):
            return True
        lk = tacc(left_type, "kind")
        rk = tacc(right_type, "kind")
        if lk in _NUMERIC_EQUALITY and rk in _NUMERIC_EQUALITY:
            return True
        if lk == "class" and rk == "class":
            lname = str(tget(left_type, "name"))
            rname = str(tget(right_type, "name"))
            return self._class_in_chain(lname, rname) or self._class_in_chain(rname, lname)
        if lk == "list" and rk == "list" and _numeric_lists(left_type, right_type):
            return True
        return False

    def _union_eq_union(
        self,
        node: ast.AST,
        op: str,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
    ) -> dict[str, Any]:
        """Equality of two closed unions, dispatched over both tag spaces.

        Impossible arm pairs answer false for `==` (true for `!=`); possible
        pairs recurse through the ordinary comparison rules. Both receivers
        pin once outside the nested dispatch, while every arm-specific prelude
        stays inside the arm branch that needs it.
        """
        left_type = tacc(left, "type")
        right_type = tacc(right, "type")
        left_pin = self._temp("uueql")
        right_pin = self._temp("uueqr")
        tset(self.locals, left_pin, left_type)
        tset(self.locals, right_pin, right_type)
        self.prelude.append(_assign_node(left_pin, left, span))
        self.prelude.append(_assign_node(right_pin, right, span))
        left_ref = _name(left_pin, left_type, span)
        right_ref = _name(right_pin, right_type, span)
        result = self._temp("uueqout")
        tset(self.locals, result, {"kind": "bool"})
        self.prelude.append(_assign_node(result, _const_bool(False, span), span))

        def compare_left(left_projected: dict[str, Any], left_arm: dict[str, Any]) -> dict[str, Any]:
            inner = self._temp("uueqinner")
            tset(self.locals, inner, {"kind": "bool"})
            self.prelude.append(_assign_node(inner, _const_bool(False, span), span))

            def compare_right(right_projected: dict[str, Any], right_arm: dict[str, Any]) -> dict[str, Any]:
                if not self._union_pair_compatible(left_arm, right_arm):
                    return _const_bool(op == "!=", span)
                return self._compare_values(node, op, left_projected, right_projected, span)

            self.prelude.extend(self._union_dispatch_statements(right_ref, inner, span, compare_right))
            return _name(inner, {"kind": "bool"}, span)

        self.prelude.extend(self._union_dispatch_statements(left_ref, result, span, compare_left))
        return _name(result, {"kind": "bool"}, span)

    def _union_eq(
        self,
        node: ast.AST,
        op: str,
        union: dict[str, Any],
        other: dict[str, Any],
        span: dict[str, Any],
        union_is_left: bool,
    ) -> dict[str, Any]:
        """Equality of a closed union and a non-union value.

        Equality is total in Python: an arm whose type cannot meet the other
        operand answers false rather than fencing. Compatible arms recurse
        through the ordinary comparison rules with both operands exactly
        typed, so user `__eq__`, container equality and numeric promotion
        keep one implementation.
        """
        other_type = tacc(other, "type")
        other_pin = self._temp("unioncmp")
        tset(self.locals, other_pin, other_type)
        self.prelude.append(_assign_node(other_pin, other, span))
        pinned_other = _name(other_pin, other_type, span)
        result = self._temp("unioneq")
        tset(self.locals, result, {"kind": "bool"})
        self.prelude.append(_assign_node(result, _const_bool(False, span), span))

        def compatible(arm: dict[str, Any]) -> bool:
            if types_equal(arm, other_type):
                return True
            ak = tacc(arm, "kind")
            ok = tacc(other_type, "kind")
            if ak in _NUMERIC_EQUALITY and ok in _NUMERIC_EQUALITY:
                return True
            if ak == "class" and ok == "class":
                aname = str(tget(arm, "name"))
                oname = str(tget(other_type, "name"))
                return self._class_in_chain(aname, oname) or self._class_in_chain(oname, aname)
            if ak == "list" and ok == "list" and _numeric_lists(arm, other_type):
                return True
            return False

        def compare_arm(projected: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
            if not compatible(arm):
                return _const_bool(op == "!=", span)
            if union_is_left:
                return self._compare_values(node, op, projected, pinned_other, span)
            return self._compare_values(node, op, pinned_other, projected, span)

        self.prelude.extend(self._union_dispatch_statements(union, result, span, compare_arm))
        return _name(result, {"kind": "bool"}, span)

    def _compare_values(
        self,
        node: ast.AST,
        op: str,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
    ) -> dict[str, Any]:
        """The two-operand compare on already-lowered values.

        Container `==`/`!=` synthesizes its loop here so container element
        types recurse through the same dispatch. `node` is only the
        fence-reporting anchor; recursion hands back the original compare.
        """
        if tget(tacc(left, "type"), "ordered") or tget(tacc(right, "type"), "ordered"):
            self.fail(node, "PS2004", "OrderedDict equality is not lowered")
        left_kind = tacc(tacc(left, "type"), "kind")
        right_kind = tacc(tacc(right, "type"), "kind")
        if _nd_is_ndarray(tacc(left, "type")) or _nd_is_ndarray(tacc(right, "type")):
            # The ndarray comparison (issue #496): two arrays of the same
            # shape, or an array and a number. The result is a bool array.
            return _ndarray_compare(self, node, op, left, right, span)
        left_is_dtype = tget(tacc(left, "type"), "name") == "nddtype"
        right_is_dtype = tget(tacc(right, "type"), "name") == "nddtype"
        if left_is_dtype or right_is_dtype:
            # numpy's dtype equality is by name, and a dtype compares equal
            # to the string of its name (`arr.dtype == "int32"` holds in
            # numpy): the comparison reads the object side's name field and
            # compares as strings. Ordering a dtype raises TypeError in
            # numpy, so only the equality pair lowers.
            if op not in {"==", "!="}:
                self.fail(node, "PS2003", "ordering a dtype raises TypeError in numpy")
            left_name = _attr(left, "name", {"kind": "str"}, span) if left_is_dtype else left
            right_name = _attr(right, "name", {"kind": "str"}, span) if right_is_dtype else right
            if not left_is_dtype and left_kind != "str":
                self.fail(node, "PS1003", "a dtype compares against a dtype or a string")
            if not right_is_dtype and right_kind != "str":
                self.fail(node, "PS1003", "a dtype compares against a dtype or a string")
            return _compare(op, left_name, right_name, span)
        same_class = (
            left_kind == "class"
            and right_kind == "class"
            and tget(tacc(left, "type"), "name") == tget(tacc(right, "type"), "name")
        )
        if same_class and tget(tacc(left, "type"), "name") in COMPARE_CLASSES:
            return _compare(op, left, right, span)
        if same_class and tget(tacc(left, "type"), "name") == "TimeZone" and op in {"==", "!="}:
            # A timezone is the fixed-offset record, so CPython's equality
            # is structural on the offset: `timezone.utc == timezone(timedelta(0))`
            # holds. Ordering still raises TypeError there, so only the
            # equality pair lowers (issue #2040).
            return _compare(op, left, right, span)
        if tget(tacc(left, "type"), "optional") or tget(tacc(right, "type"), "optional"):
            return self._opt_compare(node, op, left, right, span)
        if op in {"==", "!="} and (left_kind == "dynval" or right_kind == "dynval"):
            # The tagged dynamic sum has one equality domain. Scalars box
            # directly; list and dict displays built under the dynamic
            # expectation already carry tagged cells, so the runtime can
            # compare the sum recursively.
            if left_kind != "dynval":
                left = self._dyn_box(left, span, node)
            if right_kind != "dynval":
                right = self._dyn_box(right, span, node)
            eq = self._abi_call("builtins", "dyn.eq", [left, right], {"kind": "bool"}, "ps_dyn_eq", span)
            return _unary_node("not", eq, {"kind": "bool"}, span) if op == "!=" else eq
        if op in {"==", "!="} and left_kind == "union" and right_kind == "union":
            return self._union_eq_union(node, op, left, right, span)
        if op in {"==", "!="} and (left_kind == "union" or right_kind == "union"):
            union_is_left = left_kind == "union"
            union = left if union_is_left else right
            other = right if union_is_left else left
            return self._union_eq(node, op, union, other, span, union_is_left)
        if op in {"==", "!="}:
            if same_class:
                info = self.classes.get(str(tacc(tacc(left, "type"), "name")))
                if info is not None and thas(tacc(info, "methods"), "__eq__"):
                    called = self._dunder_call(node, left, "__eq__", [right], span)
                    if called is not None:
                        if op == "!=":
                            return _unary_node("not", called, {"kind": "bool"}, span)
                        return called
                if info is not None and tget(info, "tuple"):
                    return self._tuple_eq(node, left, right, span, negated=op == "!=")
                if info is not None:
                    # No __eq__ on a user class: CPython falls back to identity.
                    return _compare(op, left, right, span)
            tuple_l = tget(self.classes.get(str(tget(tacc(left, "type"), "name")), {}), "tuple")
            tuple_r = tget(self.classes.get(str(tget(tacc(right, "type"), "name")), {}), "tuple")
            if left_kind == "class" and right_kind == "class" and not tuple_l and not tuple_r:
                dispatched = self._compare_dispatch(node, op, left, right, span)
                if dispatched is not None:
                    return dispatched
                lname = str(tacc(tacc(left, "type"), "name"))
                rname = str(tacc(tacc(right, "type"), "name"))
                related = self._class_in_chain(lname, rname) or self._class_in_chain(rname, lname)
                if related:
                    # One inheritance chain, one layout prefix: the pointer
                    # compare is CPython's identity fallback.
                    return _compare(op, left, right, span)
                # No lowered class inherits from both: the objects cannot be
                # identical, and CPython's NotImplemented fall-through is the
                # fenced case (decision 2026-11-23, divergence 97).
                return _const_bool(op == "!=", span)
            if types_equal(tacc(left, "type"), tacc(right, "type")):
                if tacc(tacc(left, "type"), "kind") == "list":
                    return self._seq_eq(node, left, right, span, negated=op == "!=")
                if tacc(tacc(left, "type"), "kind") == "dict":
                    return self._dict_eq(node, left, right, span, negated=op == "!=")
            if _numeric_lists(tacc(left, "type"), tacc(right, "type")):
                # `list[float] == list[int]` compares element-wise; each pair
                # goes through the int/float compare, which is exact.
                return self._seq_eq(node, left, right, span, negated=op == "!=")
        if op in {"==", "!="} and (left_kind == "none" or right_kind == "none"):
            # `x == None` on a non-optional x: the optional and dynval paths
            # above already claimed their domains, so the surviving operand
            # can never hold None. CPython's answer is the constant, except
            # a user class whose __eq__ could intercept the comparison.
            other = right if left_kind == "none" else left
            other_info = {}
            if tacc(tacc(other, "type"), "kind") == "class":
                other_info = self.classes.get(str(tget(tacc(other, "type"), "name")), {})
            if not thas(tget(other_info, "methods", {}), "__eq__"):
                if tacc(tacc(other, "type"), "kind") == "none":
                    return _const_bool(op == "==", span)
                return _const_bool(op == "!=", span)
        if left_kind == "class" and right_kind == "class" and op in {"<", "<=", ">", ">="}:
            dispatched = self._compare_dispatch(node, op, left, right, span)
            if dispatched is not None:
                return dispatched
            self.fail(
                node,
                "PS2004",
                f"{op} on {tacc(tacc(left, 'type'), 'name')} and {tacc(tacc(right, 'type'), 'name')}"
                + " cannot decide the dunder",
            )
        if (
            op in {"==", "!="}
            and "bytearray" in {left_kind, right_kind}
            and {left_kind, right_kind} <= {"bytes", "bytearray"}
        ):
            # bytearray/bytes equality (issue #2477): CPython treats the two
            # as one binary sequence family - length plus byte content, in
            # either operand order. The reversed order rides its own symbol
            # so the user's evaluation order never permutes.
            if left_kind == "bytearray" and right_kind == "bytearray":
                eq = self._abi_call("builtins", "bytearray.eq", [left, right], {"kind": "bool"}, "ps_ba_eq", span)
            elif left_kind == "bytearray":
                eq = self._abi_call("builtins", "bytearray.eq", [left, right], {"kind": "bool"}, "ps_ba_eq_bytes", span)
            else:
                eq = self._abi_call("builtins", "bytearray.eq", [left, right], {"kind": "bool"}, "ps_bytes_eq_ba", span)
            return _unary_node("not", eq, {"kind": "bool"}, span) if op == "!=" else eq
        if op in {"==", "!="} and left_kind in _NUMERIC_EQUALITY and right_kind in _NUMERIC_EQUALITY:
            # CPython's bool is an int subclass. Equality normalizes it to
            # its integer value first; a bool/float pair then rides the exact
            # int/float comparison rather than a lossy double widen.
            if left_kind == "bool" and right_kind != "bool":
                left = _bool_to_int_node(left, span)
                left_kind = "int"
            if right_kind == "bool" and left_kind != "bool":
                right = _bool_to_int_node(right, span)
                right_kind = "int"
        if left_kind != right_kind or left_kind not in {
            "int",
            "float",
            "bool",
            "str",
            "bytes",
        }:
            if left_kind in _NUMERIC and right_kind in _NUMERIC:
                # int vs float promotes through sitofp, then fcmp.
                float_t = {"kind": "float"}
                if left_kind == "int":
                    left = _cast_node("int_to_float", left, float_t, span)
                else:
                    right = _cast_node("int_to_float", right, float_t, span)
                return _compare(op, left, right, span)
            self.fail(node, "PS2004", "comparisons need two values of the same scalar type")
        if left_kind == "bool" and op not in {"==", "!="}:
            self.fail(node, "PS2004", "bool ordering is not lowered")
        return _compare(op, left, right, span)

    def _identity(self, node: ast.Compare, span: dict[str, Any], negated: bool) -> dict[str, Any]:
        """`x is y` / `x is not y` where neither operand is the `None` literal.

        Heap objects (list, dict, set, class instances, exceptions) compare by
        pointer; str/bytes by backing-buffer pointer. int/float/bool carry no
        runtime address, so `is` lowers to value equality — matching CPython
        for singletons (True/False), constant-dedup'd literals, and the
        small-int cache, but answering True where CPython built two distinct
        objects. Different runtime kinds can never be the same object, so the
        compare folds to a constant.
        """
        if _empty_display_text(node.left) is not None and _empty_display_text(node.comparators[0]) is not None:
            # Two displays in one expression evaluate to two fresh objects;
            # neither carries element effects, so the identity answer folds.
            return _const_bool(negated, span)
        left = self._expr(node.left)
        right = self._expr(node.comparators[0])
        lk = tacc(tacc(left, "type"), "kind")
        rk = tacc(tacc(right, "type"), "kind")
        if lk != rk:
            return _const_bool(negated, span)
        if lk in {"int", "float", "bool"}:
            return _compare("!=" if negated else "==", left, right, span)
        if lk == "none":
            return _const_bool(not negated, span)
        if lk in {"str", "bytes", "list", "dict", "class", "exc"}:
            return _compare("is not" if negated else "is", left, right, span)
        self.fail(node, "PS2004", "is is not lowered")
        raise AssertionError("unreachable")

    def _compare_chain(self, node: ast.Compare, span: dict[str, Any]) -> dict[str, Any]:
        """`a < b < c` is the existing compares joined by the existing `and`.

        Evaluate the left, then the first middle, and compare. Each later
        middle is stored once, inside the `and` branch, so a false link does
        not evaluate the rest. `is` stays fenced. A link the one-op compare
        rejects still fences.
        """
        if len(node.ops) != len(node.comparators) or len(node.ops) < 2:
            self.fail(node, "PS2004", "chained comparisons are not lowered")
        if any(isinstance(op, (ast.Is, ast.IsNot)) for op in node.ops):
            self.fail(node, "PS2004", "is is not lowered")
        bool_t = {"kind": "bool"}
        result = self._temp("chain")
        tset(self.locals, result, bool_t)
        left_ref = self._chain_pin(node.left)
        prev_ref: ast.expr = self._chain_pin(node.comparators[0])
        first = self._one_link(node, node.ops[0], left_ref, prev_ref)
        self.prelude.append(_assign_node(result, first, span))
        for index in range(1, len(node.ops)):
            saved = self.prelude
            self.prelude = []
            try:
                operand = node.comparators[index]
                if index + 1 < len(node.ops):
                    right_ref: ast.expr = self._chain_pin(operand)
                else:
                    right_ref = operand
                link = self._one_link(node, node.ops[index], prev_ref, right_ref)
                if index + 1 < len(node.ops):
                    prev_ref = right_ref
            finally:
                inner = self.prelude
                self.prelude = saved
            inner.append(_assign_node(result, link, span))
            cond = self._truthy(_name(result, bool_t, span), span)
            self.prelude.append(_if_node(cond, inner, [], span))
        return _name(result, bool_t, span)

    def _chain_pin(self, expr: ast.expr) -> ast.Name:
        value = self._expr(expr)
        temp = self._temp("cmp")
        tset(self.locals, temp, tacc(value, "type"))
        pinned = ast.Name(id=temp, ctx=ast.Load())
        ast.copy_location(pinned, expr)
        self.prelude.append(_assign_node(temp, value, span_of(expr, self.filename)))
        return pinned

    def _one_link(self, origin: ast.Compare, op: ast.cmpop, left: ast.expr, right: ast.expr) -> dict[str, Any]:
        compare = ast.Compare(left=left, ops=[op], comparators=[right])
        ast.copy_location(compare, origin)
        return self._compare(compare, span_of(origin, self.filename))

    def _seq_eq(
        self,
        node: ast.AST,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
        *,
        negated: bool,
    ) -> dict[str, Any]:
        """`a == b` on two list or set values is length equality plus a loop.

        A set compares order-insensitively (`a[i] in b`); a list compares
        pairwise (`a[i] == b[i]`), recursing through `_compare_values` so
        nested containers work. Both operands are pinned so they evaluate
        once before the loop; a False `res` short-circuits the rest.
        """
        bool_t: dict[str, Any] = {"kind": "bool"}
        int_t: dict[str, Any] = {"kind": "int"}
        a = self._temp("eqa")
        b = self._temp("eqb")
        res = self._temp("eqr")
        idx = self._temp("eqi")
        tset(self.locals, a, tacc(left, "type"))
        tset(self.locals, b, tacc(right, "type"))
        tset(self.locals, res, bool_t)
        tset(self.locals, idx, int_t)
        a_n = _name(a, tacc(left, "type"), span)
        b_n = _name(b, tacc(right, "type"), span)
        res_n = _name(res, bool_t, span)
        idx_n = _name(idx, int_t, span)
        self.prelude.append(_assign_node(a, left, span))
        self.prelude.append(_assign_node(b, right, span))
        self.prelude.append(_assign_node(res, _compare("==", _len_call(a_n, span), _len_call(b_n, span), span), span))
        self.prelude.append(_assign_node(idx, _const_int(0, span), span))
        elem = tacc(tacc(left, "type"), "elem")
        sub_a = _subscript_node(a_n, idx_n, elem, span)
        if tget(tacc(left, "type"), "set"):
            pair: dict[str, Any] = _contains_node(b_n, sub_a, span, negated=False)
            inner: list[dict[str, Any]] = []
        else:
            sub_b = _subscript_node(b_n, idx_n, tacc(tacc(right, "type"), "elem"), span)
            saved = self.prelude
            self.prelude = []
            try:
                pair = self._compare_values(node, "==", sub_a, sub_b, span)
            finally:
                inner = self.prelude
                self.prelude = saved
        then = [*inner, _assign_node(res, pair, span)]
        body = [
            _if_node(self._truthy(res_n, span), then, [], span),
            _assign_node(idx, _binary_int("+", idx_n, _const_int(1, span), span), span),
        ]
        loop = _while_node(_compare_node("<", idx_n, _len_call(a_n, span), span), body, span)
        # `a is a` skips the loop: CPython's identity-implies-equal fast path
        # (a NaN element equals itself only under it).
        self.prelude.append(
            _if_node(
                _compare_node("is not", a_n, b_n, span),
                [_if_node(self._truthy(res_n, span), [loop], [], span)],
                [],
                span,
            )
        )
        if negated:
            return _unary_node("not", _name(res, bool_t, span), bool_t, span)
        return _name(res, bool_t, span)

    def _dict_eq(
        self,
        node: ast.AST,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
        *,
        negated: bool,
    ) -> dict[str, Any]:
        """`a == b` on two dicts: equal lengths, every `a` key in `b`, equal values.

        Iterates `a`'s key list (the `dict.keys` ABI call returns the runtime's
        insertion-ordered seq). The value lookup runs only while `res` is True,
        so a missing key never subscripts `b`.
        """
        bool_t: dict[str, Any] = {"kind": "bool"}
        int_t: dict[str, Any] = {"kind": "int"}
        key_t = tacc(tacc(left, "type"), "key")
        val_t = tacc(tacc(left, "type"), "value")
        a = self._temp("eqa")
        b = self._temp("eqb")
        ks = self._temp("eqk")
        res = self._temp("eqr")
        idx = self._temp("eqi")
        key = self._temp("eqq")
        tset(self.locals, a, tacc(left, "type"))
        tset(self.locals, b, tacc(right, "type"))
        tset(self.locals, ks, {"kind": "list", "elem": key_t})
        tset(self.locals, res, bool_t)
        tset(self.locals, idx, int_t)
        tset(self.locals, key, key_t)
        a_n = _name(a, tacc(left, "type"), span)
        b_n = _name(b, tacc(right, "type"), span)
        ks_n = _name(ks, self.locals[ks], span)
        res_n = _name(res, bool_t, span)
        idx_n = _name(idx, int_t, span)
        key_n = _name(key, key_t, span)
        self.prelude.append(_assign_node(a, left, span))
        self.prelude.append(_assign_node(b, right, span))
        self.prelude.append(_assign_node(res, _compare("==", _len_call(a_n, span), _len_call(b_n, span), span), span))
        self.prelude.append(
            _assign_node(
                ks,
                self._abi_call("builtins", "dict.keys", [a_n], self.locals[ks], "ps_dict_keys", span),
                span,
            )
        )
        self.prelude.append(_assign_node(idx, _const_int(0, span), span))
        sub_a = _subscript_node(a_n, key_n, val_t, span)
        sub_b = _subscript_node(b_n, key_n, val_t, span)
        saved = self.prelude
        self.prelude = []
        try:
            pair = self._compare_values(node, "==", sub_a, sub_b, span)
        finally:
            inner = self.prelude
            self.prelude = saved
        value_cmp = _if_node(self._truthy(res_n, span), [*inner, _assign_node(res, pair, span)], [], span)
        member_cmp = _if_node(
            self._truthy(res_n, span),
            [
                _assign_node(res, _contains_node(b_n, key_n, span, negated=False), span),
                value_cmp,
            ],
            [],
            span,
        )
        body = [
            _assign_node(key, _subscript_node(ks_n, idx_n, key_t, span), span),
            member_cmp,
            _assign_node(idx, _binary_int("+", idx_n, _const_int(1, span), span), span),
        ]
        loop = _while_node(_compare_node("<", idx_n, _len_call(ks_n, span), span), body, span)
        self.prelude.append(
            _if_node(
                _compare_node("is not", a_n, b_n, span),
                [_if_node(self._truthy(res_n, span), [loop], [], span)],
                [],
                span,
            )
        )
        if negated:
            return _unary_node("not", _name(res, bool_t, span), bool_t, span)
        return _name(res, bool_t, span)

    def _tuple_eq(
        self,
        node: ast.AST,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
        *,
        negated: bool,
    ) -> dict[str, Any]:
        """`a == b` on a synthetic tuple class is fieldwise equality.

        Each field compare runs only while `res` is True, so the first
        mismatch short-circuits the rest; field types recurse through
        `_compare_values`, so a field that is itself a container still works.
        """
        bool_t: dict[str, Any] = {"kind": "bool"}
        name = str(tacc(tacc(left, "type"), "name"))
        fields = tacc(self.classes[name], "fields")
        a = self._temp("eqa")
        b = self._temp("eqb")
        res = self._temp("eqr")
        tset(self.locals, a, tacc(left, "type"))
        tset(self.locals, b, tacc(right, "type"))
        tset(self.locals, res, bool_t)
        res_n = _name(res, bool_t, span)
        a_n = _name(a, tacc(left, "type"), span)
        b_n = _name(b, tacc(right, "type"), span)
        self.prelude.append(_assign_node(a, left, span))
        self.prelude.append(_assign_node(b, right, span))
        self.prelude.append(_assign_node(res, _const_bool(True, span), span))
        field_stmts: list[dict[str, Any]] = []
        for field in fields:
            f_a = _attr_node(a_n, tacc(field, "name"), tacc(field, "type"), span)
            f_b = _attr_node(b_n, tacc(field, "name"), tacc(field, "type"), span)
            saved = self.prelude
            self.prelude = []
            try:
                pair = self._compare_values(node, "==", f_a, f_b, span)
            finally:
                inner = self.prelude
                self.prelude = saved
            field_stmts.append(_if_node(self._truthy(res_n, span), [*inner, _assign_node(res, pair, span)], [], span))
        self.prelude.append(_if_node(_compare_node("is not", a_n, b_n, span), field_stmts, [], span))
        if negated:
            return _unary_node("not", _name(res, bool_t, span), bool_t, span)
        return _name(res, bool_t, span)

    def _contains(self, node: ast.Compare, span: dict[str, Any], negated: bool) -> dict[str, Any]:
        folded = self._const_tuple_membership(node, span, negated)
        if folded is not None:
            return folded
        if self._is_environ(node.comparators[0]):
            needle = self._expr(node.left)
            if tacc(tacc(needle, "type"), "kind") != "str":
                self.fail(node, "PS1003", "in on os.environ takes str")
            call = self._abi_call("os", "environ.contains", [needle], {"kind": "bool"}, "ps_env_has", span)
            if negated:
                return _unary_node("not", call, {"kind": "bool"}, span)
            return call
        hay = self._expr(node.comparators[0])
        # Issue #1368: a dict's key may be a tuple, and a tuple display
        # unifies with the dict's key type, so the needle lowers under that
        # type.
        needle_expect = None
        if tacc(tacc(hay, "type"), "kind") == "dict" and self._tuple_key_ok(tacc(tacc(hay, "type"), "key")):
            needle_expect = tacc(tacc(hay, "type"), "key")
        needle = self._expr(node.left, needle_expect)
        hay_kind = tacc(tacc(hay, "type"), "kind")
        if hay_kind == "class" and not tget(tacc(hay, "type"), "island"):
            # The container resolution (decision 2026-11-23, O3b): a class
            # operand with a `__contains__` definer answers the membership
            # test; without one the family falls through to the iteration
            # resolver (the element-wise `==` scan). A synthetic tuple
            # class keeps the old fence: it is a tuple display, not a
            # user container.
            if not tget(self.classes.get(str(tget(tacc(hay, "type"), "name")), {}), "tuple"):
                called = self._contains_dispatch(node, needle, hay, span, negated)
                if called is not None:
                    return called
                scanned = self._class_iteration_contains(node, needle, hay, span, negated)
                if scanned is not None:
                    return scanned
                self.fail(node, "PS2002", f"in on {tget(tacc(hay, 'type'), 'name')} needs __contains__ or __iter__")
        if hay_kind == "bytearray":
            # `x in ba` (issue #2477): the substring test for a bytes or
            # bytearray needle, the byte membership for an int needle -
            # CPython's exact two-shape contract.
            nk = tacc(tacc(needle, "type"), "kind")
            if nk not in {"bytes", "bytearray", "int"}:
                self.fail(node, "PS1003", "in on bytearray takes a bytes, bytearray, or int")
            sym = {"bytes": "ps_ba_contains_bytes", "bytearray": "ps_ba_contains_ba", "int": "ps_ba_contains_int"}[nk]
            call = self._abi_call("builtins", "bytearray.contains", [hay, needle], {"kind": "bool"}, sym, span)
            return _unary_node("not", call, {"kind": "bool"}, span) if negated else call
        if hay_kind in {"str", "bytes"}:
            if tacc(tacc(needle, "type"), "kind") != hay_kind:
                self.fail(node, "PS1003", f"in on {hay_kind} takes {hay_kind}")
        elif hay_kind == "list":
            if tacc(tacc(tacc(hay, "type"), "elem"), "kind") not in _SCALAR or not types_equal(
                tacc(needle, "type"), tacc(tacc(hay, "type"), "elem")
            ):
                self.fail(node, "PS1003", "in on a list takes an element of that list")
        elif hay_kind == "dict":
            if not types_equal(tacc(needle, "type"), tacc(tacc(hay, "type"), "key")):
                self.fail(node, "PS1003", "in on a dict takes a key")
        else:
            self.fail(node, "PS2002", "in is lowered for str, bytes, list, and dict")
        if (
            hay_kind == "list"
            and not tget(tacc(hay, "type"), "set")
            and tacc(tacc(tacc(hay, "type"), "elem"), "kind") == "float"
        ):
            return self._float_list_membership(needle, hay, span, negated)
        return _contains_node(hay, needle, span, negated=negated)

    def _float_list_membership(
        self, needle: dict[str, Any], hay: dict[str, Any], span: dict[str, Any], negated: bool
    ) -> dict[str, Any]:
        """Float list membership is ==, so NaN is not a member of a list of NaNs.

        Int and str lists stay on the contains helper. A set stays there too.
        """
        int_t = {"kind": "int"}
        float_t = {"kind": "float"}
        bool_t = {"kind": "bool"}
        held = self._temp("fneedle")
        src = self._temp("fseq")
        idx = self._temp("fidx")
        length = self._temp("flen")
        found = self._temp("fhas")
        item = self._temp("felt")
        tset(self.locals, held, float_t)
        tset(self.locals, src, tacc(hay, "type"))
        tset(self.locals, idx, int_t)
        tset(self.locals, length, int_t)
        tset(self.locals, found, bool_t)
        tset(self.locals, item, float_t)
        self.prelude.extend(
            [
                _assign_node(held, needle, span),
                _assign_node(src, hay, span),
                _assign_node(length, _len_call(_name(src, tacc(hay, "type"), span), span), span),
                _assign_node(idx, _const_int(0, span), span),
                _assign_node(found, _const_bool(False, span), span),
                _while_node(
                    _compare_node("<", _name(idx, int_t, span), _name(length, int_t, span), span),
                    [
                        _assign_node(
                            item,
                            _subscript_node(
                                _name(src, tacc(hay, "type"), span), _name(idx, int_t, span), float_t, span
                            ),
                            span,
                        ),
                        _if_node(
                            _compare_node("==", _name(item, float_t, span), _name(held, float_t, span), span),
                            [_assign_node(found, _const_bool(True, span), span)],
                            [],
                            span,
                        ),
                        _assign_node(idx, _binary_int("+", _name(idx, int_t, span), _const_int(1, span), span), span),
                    ],
                    span,
                ),
            ]
        )
        result = _name(found, bool_t, span)
        if negated:
            return _unary_node("not", result, bool_t, span)
        return result

    def _const_tuple_membership(self, node: ast.Compare, span: dict[str, Any], negated: bool) -> dict[str, Any] | None:
        """`value in (c0, c1, ...)` of one const type is `==` joined by `or`.

        The tuple is not a class. Empty is false. One element is one `==`.
        `not in` is `not` of that test. A name, a list, a mix, or a non-constant
        element stays on the ordinary path.
        """
        hay = node.comparators[0]
        if not isinstance(hay, ast.Tuple) or any(isinstance(elt, ast.Starred) for elt in hay.elts):
            return None
        kinds = [_plain_const_kind(elt) for elt in hay.elts]
        if any(kind is None for kind in kinds) or len(set(kinds)) > 1:
            return None
        needle = self._expr(node.left)
        if not hay.elts:
            self.prelude.append(_expr_stmt_node(needle, span))
            return _const_bool(negated, span)
        elem = kinds[0]
        if tacc(tacc(needle, "type"), "kind") != elem:
            if len(hay.elts) < 2:
                self.fail(hay, "PS2002", "tuples need at least two fields")
            self.fail(node, "PS2002", "in is lowered for str, bytes, list, and dict")
        temp = self._temp("in")
        tset(self.locals, temp, tacc(needle, "type"))
        self.prelude.append(_assign_node(temp, needle, span))
        compares: list[ast.expr] = []
        for elt in hay.elts:
            left = ast.Name(id=temp, ctx=ast.Load())
            ast.copy_location(left, node.left)
            compare = ast.Compare(left=left, ops=[ast.Eq()], comparators=[elt])
            ast.copy_location(compare, node)
            compares.append(compare)
        if len(compares) == 1:
            test = self._expr(compares[0])
        else:
            chain = ast.BoolOp(op=ast.Or(), values=compares)
            ast.copy_location(chain, node)
            test = self._boolop(chain, span)
        if negated:
            return {"kind": "unary", "op": "not", "operand": test, "type": {"kind": "bool"}, "span": span}
        return test

    def _opt_compare(
        self,
        node: ast.AST,
        op: str,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
    ) -> dict[str, Any]:
        """`==`/`!=` on a tagged optional: compare tags, then values.

        Both-untagged compares equal (None == None). Against a bare value the
        tag must be set and the value equal; a non-optional operand of another
        type can never equal it, so the compare folds to a constant.
        """
        bool_t = {"kind": "bool"}
        if op not in {"==", "!="}:
            self.fail(node, "PS2004", "ordering an optional is not lowered")
        if tget(tacc(left, "type"), "optional") and tget(tacc(right, "type"), "optional"):
            return self._opt_opt_eq(node, left, right, span, negated=op == "!=")
        side, other = (left, right) if tget(tacc(left, "type"), "optional") else (right, left)
        if tacc(tacc(other, "type"), "kind") == "none":
            tag = _attr(side, "_tag", bool_t, span)
            if op == "!=":
                return tag
            return _unary_node("not", tag, bool_t, span)
        if not types_equal(tacc(other, "type"), tacc(tacc(side, "type"), "elem")):
            return _const_bool(op == "!=", span)
        o = self._temp("optcmp")
        tset(self.locals, o, tacc(side, "type"))
        self.prelude.append(_assign_node(o, side, span))
        oname = _name(o, tacc(side, "type"), span)
        tag = _attr(oname, "_tag", bool_t, span)
        val = _attr(oname, "_val", tacc(tacc(side, "type"), "elem"), span)
        saved = self.prelude
        self.prelude = []
        inner = self._compare_values(node, "==", val, other, span)
        inner_pre = self.prelude
        self.prelude = saved
        res = self._temp("optcmp")
        tset(self.locals, res, bool_t)
        self.prelude.append(_assign_node(res, tag, span))
        self.prelude.append(
            _if_node(_attr(oname, "_tag", bool_t, span), [*inner_pre, _assign_node(res, inner, span)], [], span)
        )
        base = _name(res, bool_t, span)
        if op == "!=":
            return _unary_node("not", base, bool_t, span)
        return base

    def _opt_opt_eq(
        self,
        node: ast.AST,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
        *,
        negated: bool,
    ) -> dict[str, Any]:
        bool_t = {"kind": "bool"}
        la = self._temp("optcmp")
        lb = self._temp("optcmp")
        tset(self.locals, la, tacc(left, "type"))
        tset(self.locals, lb, tacc(right, "type"))
        self.prelude.append(_assign_node(la, left, span))
        self.prelude.append(_assign_node(lb, right, span))
        aname = _name(la, tacc(left, "type"), span)
        bname = _name(lb, tacc(right, "type"), span)
        tag_a = _attr(aname, "_tag", bool_t, span)
        tag_b = _attr(bname, "_tag", bool_t, span)
        if types_equal(tacc(tacc(left, "type"), "elem"), tacc(tacc(right, "type"), "elem")):
            saved = self.prelude
            self.prelude = []
            val_eq = self._compare_values(
                node,
                "==",
                _attr(aname, "_val", tacc(tacc(left, "type"), "elem"), span),
                _attr(bname, "_val", tacc(tacc(right, "type"), "elem"), span),
                span,
            )
            val_pre = self.prelude
            self.prelude = saved
        else:
            # `int | None` vs `str | None` can still tie on both-None; the
            # value arms never equal each other.
            val_eq = _const_bool(False, span)
            val_pre = []
        res = self._temp("optcmp")
        tset(self.locals, res, bool_t)
        then_b = [
            _assign_node(res, tag_b, span),
            _if_node(tag_b, [*val_pre, _assign_node(res, val_eq, span)], [], span),
        ]
        else_b = [_assign_node(res, _unary_node("not", tag_b, bool_t, span), span)]
        self.prelude.append(_if_node(tag_a, then_b, else_b, span))
        base = _name(res, bool_t, span)
        if negated:
            return _unary_node("not", base, bool_t, span)
        return base


_NUMERIC = {"int", "float"}
_NUMERIC_EQUALITY = {"bool", "int", "float"}


def _bool_to_int_node(value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The `int()` conversion node for a bool, without routing through the source-level call gate."""
    return {
        "kind": "call",
        "callee": {"kind": "builtin", "name": "int"},
        "args": [value],
        "type": {"kind": "int"},
        "span": span,
    }


def _is_empty_display(node: ast.expr) -> bool:
    """`[]` or `{}`: a display with no elements, which carries no type of its own."""
    return (isinstance(node, ast.List) and not node.elts) or (isinstance(node, ast.Dict) and not node.keys)


def _numeric_lists(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Two plain lists whose elements are int and float (either way round)."""
    if tget(left, "kind") != "list" or tget(right, "kind") != "list":
        return False
    if tget(left, "set") or tget(right, "set") or tget(left, "optional") or tget(right, "optional"):
        return False
    lk = tacc(tacc(left, "elem"), "kind")
    rk = tacc(tacc(right, "elem"), "kind")
    return lk in _NUMERIC and rk in _NUMERIC and lk != rk


def _mk_span(span: dict[str, Any]) -> _ir.Span:
    """The Span record the dict-IR span spells."""
    return dict_to_span_local(span)


def _mk_type(typ: dict[str, Any]) -> Any:
    """The T record the dict-IR type spells; union-carrying types stay raw."""
    if isinstance(typ, dict) and _carries_union(typ):
        return typ
    return dict_to_type(typ)


def dict_to_span_local(span: dict[str, Any]) -> _ir.Span:
    """The typed span one dict-IR span spells."""
    return _ir.Span(
        tacc(span, "file"), tacc(span, "line"), tacc(span, "col"), tacc(span, "endLine"), tacc(span, "endCol")
    )


def _compare_node(op: str, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The compare node; its type is always bool."""
    return _ir.compare(op, dict_to_node(left), dict_to_node(right), _ir.t_leaf("bool"), _mk_span(span))


def _unary_node(op: str, operand: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The unary operation node."""
    return _ir.unary(op, dict_to_node(operand), _mk_type(typ), _mk_span(span))


def _cast_node(op: str, value: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The cast node."""
    return _ir.cast(op, dict_to_node(value), _mk_type(typ), _mk_span(span))


def _contains_node(
    hay: dict[str, Any], needle: dict[str, Any], span: dict[str, Any], *, negated: bool
) -> dict[str, Any]:
    """The membership test node."""
    return _ir.contains(dict_to_node(hay), dict_to_node(needle), _ir.t_leaf("bool"), _mk_span(span), negated)


def _subscript_node(
    value: dict[str, Any], index: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The subscript read node."""
    return _ir.subscript(dict_to_node(value), dict_to_node(index), _mk_type(typ), _mk_span(span))


def _assign_node(target: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The assignment statement node."""
    return _ir.assign(target, dict_to_node(value), _mk_span(span))


def _attr_node(value: dict[str, Any], name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The attribute read node."""
    return _ir.attr(name, _mk_type(typ), dict_to_node(value), _mk_span(span))


def _if_node(
    cond: dict[str, Any], then: list[dict[str, Any]], else_: list[dict[str, Any]], span: dict[str, Any]
) -> dict[str, Any]:
    """The if statement node."""
    return _ir.if_stmt(
        dict_to_node(cond),
        [dict_to_node(item) for item in then],
        [dict_to_node(item) for item in else_],
        _mk_span(span),
    )


def _while_node(cond: dict[str, Any], body: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
    """The while statement node."""
    return _ir.while_stmt(dict_to_node(cond), [dict_to_node(item) for item in body], _mk_span(span))


def _expr_stmt_node(expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The expression statement node."""
    return _ir.expr_stmt(dict_to_node(expr), _mk_span(span))
