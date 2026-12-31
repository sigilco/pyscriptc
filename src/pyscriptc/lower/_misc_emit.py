"""Small emit helpers, split verbatim from `lower.__init__`.

`MiscEmitMixin` holds the small statement and expression emit helpers that
do not belong to a larger family: subscript and attribute stores, set
displays, comprehensions, tuple constants, the
`is None` compare, the global-slot read-name probe, tuple materialization,
and the temp counter. `Lowerer` composes it, so every method stays reachable
as `self._setitem(...)` and friends. Every body below is the code that lived
in `lower.__init__`, unchanged: the IR and diagnostics are byte-identical.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.errors import span_of
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import (
    _assign,
    _attr,
    _carries_union,
    _const_none,
    _const_str,
    _dotted,
    _is_none_expr,
    _name,
    _node_kind,
    _node_type_kind,
    _show,
    _tuple_assign,
    _type_kind,
)
from pyscriptc.lower._ndarray import _is_ndarray as _nd_is_ndarray
from pyscriptc.tacc import tacc, tget, tmerge, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type
from pyscriptc.tirserde import dict_to_span as dict_to_span_local


class _CompTargetRenamer(ast.NodeTransformer):
    """Rename comprehension-scope references to the fresh target bindings.

    Nested comprehensions shadow: a nested generator that binds the same
    name keeps its own variable, so the mapping lifts for the nested
    comprehension's body while its outermost iterable still evaluates in
    the enclosing comprehension's scope (issue #1627).
    """

    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if isinstance(node.ctx, ast.Load) and node.id in self.mapping:
            return ast.copy_location(ast.Name(id=self.mapping[node.id], ctx=ast.Load()), node)
        return node

    def _comp_targets(self, node: ast.AST) -> set[str]:
        names: set[str] = set()
        for gen in node.generators:  # type: ignore[attr-defined]
            target = gen.target
            elts = target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]
            for elt in elts:
                if isinstance(elt, ast.Name):
                    names.add(elt.id)
        return names

    def _nested_comp(self, node: ast.AST) -> ast.AST:
        bound = self._comp_targets(node)
        gens = node.generators  # type: ignore[attr-defined]
        gens[0].iter = self.visit(gens[0].iter)
        saved = self.mapping
        self.mapping = {k: v for k, v in self.mapping.items() if k not in bound}
        try:
            for gen in gens[1:]:
                gen.iter = self.visit(gen.iter)
            for gen in gens:
                gen.ifs = [self.visit(cond) for cond in gen.ifs]
            if isinstance(node, ast.DictComp):
                node.key = self.visit(node.key)
                node.value = self.visit(node.value)
            else:
                node.elt = self.visit(node.elt)  # type: ignore[attr-defined]
        finally:
            self.mapping = saved
        return node

    def visit_ListComp(self, node: ast.ListComp) -> ast.AST:
        return self._nested_comp(node)

    def visit_SetComp(self, node: ast.SetComp) -> ast.AST:
        return self._nested_comp(node)

    def visit_DictComp(self, node: ast.DictComp) -> ast.AST:
        return self._nested_comp(node)

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> ast.AST:
        return self._nested_comp(node)


def _expr_node(expr: dict[str, Any], span: dict[str, Any]) -> Any:
    """The expression statement node."""

    return _ir.expr_stmt(dict_to_node(expr), _mk_span(span))


def _setitem_node(container: dict[str, Any], index: dict[str, Any], value: dict[str, Any], span: dict[str, Any]) -> Any:
    """The container store node."""

    return _ir.setitem_stmt(dict_to_node(container), dict_to_node(index), dict_to_node(value), _mk_span(span))


def _setattr_node(obj: dict[str, Any], name: str, value: dict[str, Any], span: dict[str, Any]) -> Any:
    """The attribute write node."""

    return _ir.setattr_stmt(dict_to_node(obj), name, dict_to_node(value), _mk_span(span))


def _list_empty_node(typ: dict[str, Any], span: dict[str, Any]) -> Any:
    """The empty list display node."""

    return _ir.list_lit([], _mk_type(typ), _mk_span(span))


def _const_flag_node(value: bool, span: dict[str, Any]) -> Any:
    """The int constant node one slice-bound `"True"`/`"False"` const spells."""

    return _ir.const_node(_ir.P_INT, str(value), _ir.t_leaf("int"), _mk_span(span))


def _mk_span(span: dict[str, Any]) -> Any:
    """The Span record the dict-IR span spells."""

    return dict_to_span_local(span)


def _mk_type(typ: dict[str, Any]) -> Any:
    """The T record the dict-IR type spells; union-carrying types stay raw."""
    if isinstance(typ, dict) and _carries_union(typ):
        return typ
    return dict_to_type(typ)


def _one_identity_note(name: str, typ: dict[str, Any]) -> str:
    """The substitute sentence every module-constant-identity fence ends on.

    `module_needs_slot` containers keep one pointer only when they take a
    global slot, and the slot path wants an annotation (#512), so the fix the
    diagnostics name is always the same.
    """

    return f"annotate {name} ({name}: {_show(typ)} = ...) so the container keeps one identity"


def _function_call(name: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The call node one dict-IR function callee spells."""
    return _ir.call(
        _ir.function_callee(name),
        [dict_to_node(arg) for arg in args],
        dict_to_type(typ),
        _mk_span(span),
        "",
        "",
        -1,
    )


class MiscEmitMixin:
    def _class_attr_write_fence(self, target: ast.Attribute) -> None:
        """`C.a = v` on the class itself, not an instance (D4a, issue #439).

        The compiled subset keeps class state on instances and has no
        descriptor objects, so a class-level write has no lowering: it
        fences with its own message instead of the generic "not a field"
        one.
        """
        if not isinstance(target.value, ast.Name):
            return
        name = target.value.id
        class_name = self.class_aliases.get(name, name)
        if class_name not in self.classes:
            return
        info = self.classes[class_name]
        if tget(info, "method_kind", {}).get(target.attr) == "property":
            self.fail(
                target,
                "PS2002",
                f"{class_name}.{target.attr} writes the property on the class: the subset keeps "
                "class state on instances (write it on an instance)",
            )
        self.fail(
            target,
            "PS2002",
            f"{class_name}.{target.attr} writes a class attribute: the subset keeps "
            "class state on instances (an instance field or a property setter)",
        )

    def _module_const_container(self, node: ast.expr) -> tuple[str, dict[str, Any]] | None:
        """`(name, type)` when `node` reads a module-scope container constant.

        A module constant re-emits its literal at every read, so a mutation
        bound through the name lands on a fresh copy no slot keeps (issue
        #525): `xs.sort()` sorts a list nothing else sees, `xs[i] = v` writes
        a throwaway, `ys = xs` freezes the value at bind time. The probe
        walks the subscript spine — `xs[0].sort()` and `d["k"][0] = v` reach
        the copy through the same name — and mirrors `_name`'s resolution
        order so a shadowing local, capture or active slot is not caught.
        Only a literal `list`/`dict` node is a fresh copy: a `call` constant
        (a `global_get` read, a `re.compile` pattern) re-runs the same lookup
        every read and keeps its identity.
        """
        while isinstance(node, ast.Subscript):
            node = node.value
        if not isinstance(node, ast.Name):
            return None
        name = node.id
        if name in self.locals or name in self.captures:
            return None
        slot = self.global_slots.get(name)
        if slot is not None and tget(slot, "active"):
            return None
        found = self.constants.get(name)
        if found is None or tget(found, "frozen"):
            return None
        if tget(found, "kind") in {"list", "dict"}:
            return name, tacc(found, "type")
        return None

    def _fill_multiply(self, node: ast.expr) -> tuple[ast.expr, ast.expr, bool] | None:
        """The `[v] * k` fill shape: a single-element list literal times any
        expression, either operand order. Returns (element, count, elt_first)
        where elt_first records the binop's own evaluation order, or None when
        the shape does not match."""
        if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Mult):
            return None

        def one_element_list(candidate: ast.expr) -> ast.expr | None:
            if (
                isinstance(candidate, ast.List)
                and len(candidate.elts) == 1
                and not isinstance(candidate.elts[0], ast.Starred)
            ):
                return candidate.elts[0]
            return None

        left_list = one_element_list(node.left)
        if left_list is not None:
            return left_list, node.right, True
        right_list = one_element_list(node.right)
        if right_list is not None:
            return right_list, node.left, False
        return None

    def _setitem(self, stmt: ast.Assign, span: dict[str, Any]) -> dict[str, Any]:
        target = stmt.targets[0]
        assert isinstance(target, ast.Subscript)
        if self._is_environ(target.value):
            # `os.environ[key] = value` (issue #1819): both sides str, the
            # write rides setenv with overwrite.
            key = self._expr(target.slice)
            if tacc(tacc(key, "type"), "kind") != "str":
                self.fail(target, "PS1003", "an os.environ key is str")
            value = self._expr(stmt.value)
            if tacc(tacc(value, "type"), "kind") != "str":
                self.fail(stmt, "PS1003", "an os.environ value is str")
            call = self._abi_call("os", "environ.setitem", [key, value], {"kind": "none"}, "ps_os_setenv", span)
            return _expr_node(call, span)
        const = self._module_const_container(target.value)
        if const is not None:
            name, typ = const
            self.fail(
                target,
                "PS2002",
                f"{name} is a module-scope constant: every read is a fresh copy, so the "
                f"item store lands on a container nothing keeps — {_one_identity_note(name, typ)}",
            )
        if isinstance(target.slice, ast.Slice):
            # `xs[a:b] = ys` splices a list, growing or shrinking it; a step
            # stays fenced with the slice-read message.
            slc = target.slice
            container = self._expr(target.value)
            kind = _node_type_kind(container)
            if tget(tacc(container, "type"), "island"):
                # `arr[a:b] = v` on an island object: the slice object builds
                # island-side and the write rides operator.setitem.
                def slice_bound(expr: ast.expr | None) -> dict[str, Any]:
                    if expr is None:
                        return _const_none(span)
                    return self._expr(expr)

                start_arg = slice_bound(slc.lower)
                stop_arg = slice_bound(slc.upper)
                step_arg = slice_bound(slc.step)
                fill_value = self._expr(stmt.value)
                for arg in (start_arg, stop_arg, step_arg, fill_value):
                    self._island_check_arg(stmt, arg)
                slice_obj = self._island_module_invoke(stmt, "builtins", "slice", [start_arg, stop_arg, step_arg], span)
                call = self._island_operator_invoke(stmt, "setitem", [container, slice_obj, fill_value], span)
                return _expr_node(call, span)
            if kind == "list" and tget(tacc(container, "type"), "set"):
                self.fail(target, "PS2002", "a set has no item assignment")
            if kind == "bytearray":
                # `ba[a:b] = x` (issue #2477): the splice replaces the window
                # in place, growing or shrinking - every alias observes it.
                # The bytes source wraps in a scratch sequence runtime-side;
                # the bytearray source splices directly. A stepped slice
                # keeps the exact-length discipline unlowered for now.
                if slc.step is not None:
                    self.fail(target, "PS2002", "slices are not lowered")
                value = self._expr(stmt.value, {"kind": "list", "elem": {"kind": "int"}})
                vkind = _node_type_kind(value)
                list_source_pin = None
                if vkind == "list" and _type_kind(tacc(tacc(value, "type"), "elem")) == "int":
                    list_source_pin = self._pin(value, self.prelude, span)
                if vkind not in {"bytes", "bytearray"} and list_source_pin is None:
                    self.fail(stmt, "PS1003", "a bytearray slice assignment takes a bytes or bytearray")
                container = self._pin(container, self.prelude, span)
                start, has_start = self._slice_bound(slc.lower, span)
                start = self._pin_slice_int(start, span)
                stop, has_stop = self._slice_bound(slc.upper, span)
                stop = self._pin_slice_int(stop, span)
                flags = [
                    _const_flag_node(has_start, span),
                    _const_flag_node(has_stop, span),
                ]
                if list_source_pin is not None:
                    # A list[int] source validates into a hidden bytearray
                    # after the slice bounds evaluate but before the splice.
                    # That keeps CPython's atomic error behavior: an
                    # out-of-range byte leaves the receiver untouched even
                    # when valid elements precede it.
                    item_name = self._temp("splicev")
                    temp_name = self._temp("splicetmp")
                    item = ast.Name(id=item_name, ctx=ast.Load())
                    temp = ast.Name(id=temp_name, ctx=ast.Load())
                    statements = [
                        ast.Assign(
                            targets=[ast.Name(id=temp_name, ctx=ast.Store())],
                            value=ast.Call(
                                func=ast.Name(id="bytearray", ctx=ast.Load()),
                                args=[ast.Constant(value=0)],
                                keywords=[],
                            ),
                        ),
                        ast.For(
                            target=ast.Name(id=item_name, ctx=ast.Store()),
                            iter=ast.Name(id=tacc(list_source_pin, "id"), ctx=ast.Load()),
                            body=[
                                ast.Expr(
                                    value=ast.Call(
                                        func=ast.Attribute(value=temp, attr="append", ctx=ast.Load()),
                                        args=[item],
                                        keywords=[],
                                    )
                                )
                            ],
                            orelse=[],
                            type_comment=None,
                        ),
                    ]
                    for statement in statements:
                        ast.copy_location(statement, stmt)
                        ast.fix_missing_locations(statement)
                        self.prelude.extend(self._stmt(statement))
                    value = _name(temp_name, self.locals[temp_name], span)
                    vkind = "bytearray"
                sym = "ps_seq_splice" if vkind == "bytearray" else "ps_ba_splice_bytes"
                call = self._abi_call(
                    "builtins",
                    "bytearray.setslice",
                    [container, start, stop, *flags, value],
                    {"kind": "none"},
                    sym,
                    span,
                )
                return _expr_node(call, span)
            if kind != "list":
                self.fail(target, "PS2002", "slice assignment targets a list")
            if slc.step is not None:
                self.fail(target, "PS2002", "slices are not lowered")
            fill = self._fill_multiply(stmt.value)
            if fill is not None:
                # `xs[a:b] = [v] * k`: emit a direct fill instead of
                # materializing the multiply and copying it back out - the
                # measured compiled cost of the materialization is ~20x the
                # splice it feeds (issue #2059). Operands evaluate in the
                # binop's own order so side effects observe the same sequence.
                elt_node, count_node, elt_first = fill
                if elt_first:
                    elt = self._expr(elt_node, tacc(tacc(container, "type"), "elem"))
                    count = self._expr(count_node, {"kind": "int"})
                else:
                    count = self._expr(count_node, {"kind": "int"})
                    elt = self._expr(elt_node, tacc(tacc(container, "type"), "elem"))
                if _node_type_kind(count) != "int":
                    self.fail(stmt, "PS1003", "slice assignment takes a list of the same element type")
                self._expect(stmt, tacc(elt, "type"), tacc(tacc(container, "type"), "elem"), "list item")
                start, has_start = self._slice_bound(slc.lower, span)
                stop, has_stop = self._slice_bound(slc.upper, span)
                flags = [
                    _const_flag_node(has_start, span),
                    _const_flag_node(has_stop, span),
                ]
                call = self._abi_call(
                    "builtins",
                    "list.fillsplice",
                    [container, start, stop, *flags, elt, count],
                    {"kind": "none"},
                    "ps_seq_fill_splice",
                    span,
                )
                return _expr_node(call, span)
            value = self._expr(stmt.value)
            if _node_type_kind(value) != "list" or not types_equal(
                tacc(tacc(value, "type"), "elem"), tacc(tacc(container, "type"), "elem")
            ):
                self.fail(stmt, "PS1003", "slice assignment takes a list of the same element type")
            start, has_start = self._slice_bound(slc.lower, span)
            stop, has_stop = self._slice_bound(slc.upper, span)
            flags = [
                _const_flag_node(has_start, span),
                _const_flag_node(has_stop, span),
            ]
            call = self._abi_call(
                "builtins",
                "list.setslice",
                [container, start, stop, *flags, value],
                {"kind": "none"},
                "ps_seq_splice",
                span,
            )
            return _expr_node(call, span)
        container = self._expr(target.value)
        kind = _node_type_kind(container)
        # Issue #1368: a dict's key may be a tuple, and a tuple display
        # unifies with the dict's key type, so the index lowers under that
        # type (`d["a", None] = 1` against `dict[tuple[str, str | None],
        # int]` boxes the None arm into the key tuple's field optional).
        index_expect = None
        if kind == "dict" and self._tuple_key_ok(tacc(tacc(container, "type"), "key")):
            index_expect = tacc(tacc(container, "type"), "key")
        index = self._expr(target.slice, index_expect)
        if tget(tacc(container, "type"), "island"):
            # `arr[i] = v` on an island object: operator.setitem island-side
            # reproduces PyObject_SetItem exactly - numpy's casting rules,
            # mask writes, everything.
            value = self._expr(stmt.value)
            self._island_check_arg(stmt, index)
            self._island_check_arg(stmt, value)
            call = self._island_operator_invoke(stmt, "setitem", [container, index, value], span)
            return _expr_node(call, span)
        if _nd_is_ndarray(tacc(container, "type")):
            # `a[i] = v` on an ndarray (issue #496): the element write. The
            # runtime converts the value to the array's dtype.
            if _node_type_kind(index) != "int":
                self.fail(target, "PS1003", "an ndarray index is an int")
            value = self._expr(stmt.value)
            if _node_type_kind(value) not in {"int", "float"}:
                self.fail(stmt, "PS1003", "an ndarray element is a number")
            call = self._abi_call(
                "pyscriptc_ndarray", "setitem", [container, index, value], {"kind": "none"}, "ps_nd_setitem", span
            )
            return _expr_node(call, span)
        if kind == "bytearray":
            # `ba[i] = x` (issue #2477): the write validates the byte range
            # in the runtime op - the structural seqset cannot know the cell
            # is a byte, so the store is an abi call the way the ndarray's is.
            if _node_type_kind(index) != "int":
                self.fail(target, "PS1003", "a bytearray index is int")
            value = self._expr(stmt.value)
            if _node_type_kind(value) != "int":
                self.fail(stmt, "PS1003", "a bytearray item is an int")
            call = self._abi_call(
                "builtins", "bytearray.setitem", [container, index, value], {"kind": "none"}, "ps_ba_set", span
            )
            return _expr_node(call, span)
        if kind == "list" and tget(tacc(container, "type"), "set"):
            self.fail(target, "PS2002", "a set has no item assignment")
        if kind == "list":
            if _node_type_kind(index) != "int":
                self.fail(target, "PS1003", "a list index is int")
            value = self._expr(stmt.value, tacc(tacc(container, "type"), "elem"))
            self._expect(stmt, tacc(value, "type"), tacc(tacc(container, "type"), "elem"), "list item")
        elif kind == "dict":
            self._expect(target, tacc(index, "type"), tacc(tacc(container, "type"), "key"), "dict key")
            value = self._expr(stmt.value, tacc(tacc(container, "type"), "value"))
        elif kind == "class" and tget(tacc(container, "type"), "name") == "EmailMessage":
            # `msg[name] = value`: the header store (issue #1268). The name
            # and the value are both str; the runtime owns the header list.
            if _node_type_kind(index) != "str":
                self.fail(target, "PS1003", "a message header name is str")
            value = self._expr(stmt.value)
            if _node_type_kind(value) != "str":
                self.fail(target, "PS1003", "a message header value is str")
            call = self._abi_call(
                "email",
                "header.set",
                [container, index, value],
                {"kind": "none"},
                "ps_email_header_set",
                span,
            )
            return _expr_node(call, span)
        elif kind == "class" and not tget(tacc(container, "type"), "island"):
            # The container resolution (decision 2026-11-23, O3b): a class
            # operand with a `__setitem__` definer takes the index and the
            # value; the value type is the definer's second parameter.
            value_t = self._setitem_value_type(tacc(container, "type"), "__setitem__")
            if value_t is not None:
                value = self._expr(stmt.value, value_t)
                called = self._setitem_dispatch(stmt, container, index, value, span)
                if called is not None:
                    return _expr_node(called, span)
            self.fail(target, "PS2002", f"{tacc(tacc(container, 'type'), 'name')} has no item assignment")
        else:
            self.fail(target, "PS2002", "item assignment targets a list or dict")
        return _setitem_node(container, index, value, span)

    def _setattr(self, stmt: ast.Assign, span: dict[str, Any]) -> dict[str, Any]:
        target = stmt.targets[0]
        assert isinstance(target, ast.Attribute)
        return self._setattr_target(target, stmt.value, stmt, span)

    def _setattr_target(
        self, target: ast.Attribute, value_node: ast.expr, report: ast.AST, span: dict[str, Any]
    ) -> dict[str, Any]:
        self._class_attr_write_fence(target)
        obj = self._expr(target.value)
        if _node_type_kind(obj) != "class":
            self.fail(target, "PS2001", f"attribute assignment is not lowered ({_dotted(target)})")
        if tget(tacc(obj, "type"), "optional") and _type_kind(tget(tacc(obj, "type"), "elem", {})) == "class":
            # `x.f = v` on a `T | None` cell: CPython raises AttributeError
            # when the tag is unset; a set tag writes through `_val`.
            obj = self._opt_payload(obj, target.attr, span)
        class_name = tacc(tacc(obj, "type"), "name")
        # boxed:begin
        # An island handle is opaque, and the seam carries values one way:
        # a compiled attribute write would have to carry the value back into
        # the island, so it fences instead of reaching a native field table.
        if tget(tacc(obj, "type"), "island"):
            self.fail(
                target,
                "PS2001",
                f"{class_name} is an island handle: mutate it on the island, or read the result back",
            )
        # boxed:end
        if class_name == "Thread" and target.attr in {"daemon", "name"}:
            # `thread.daemon = flag` / `thread.name = text` (issue #1819, the
            # threading.Timer shape hermes spells): the runtime record holds
            # both, the daemon write raising on an active thread like CPython.
            value = self._expr(value_node)
            if target.attr == "daemon":
                if tacc(tacc(value, "type"), "kind") != "bool":
                    self.fail(target, "PS1003", "Thread.daemon is a bool")
                call = self._abi_call(
                    "threading", "Thread.set_daemon", [obj, value], {"kind": "none"}, "ps_thread_set_daemon", span
                )
                return _expr_node(call, span)
            if tacc(tacc(value, "type"), "kind") != "str":
                self.fail(target, "PS1003", "Thread.name is a str")
            call = self._abi_call(
                "threading", "Thread.set_name", [obj, value], {"kind": "none"}, "ps_thread_set_name", span
            )
            return _expr_node(call, span)
        info = self.classes.get(class_name)
        if info is None:
            # Issue #1432: the class's own collection fenced (its fence is
            # already recorded), so the name resolves to a class type with
            # no record here. The read path fences the same shape; the
            # write path fences too instead of crashing on the lookup.
            self.fail(target, "PS2002", f"{class_name} did not lower")
        if tget(info, "namedtuple"):
            self.fail(target, "PS2002", f"{class_name}.{target.attr} is read-only on a namedtuple")
        hook = self._setattr_hook(class_name)
        if hook is not None and not (
            self.in_setattr_hook and isinstance(target.value, ast.Name) and target.value.id == "self"
        ):
            # D3 (issue #436): every write on a class whose MRO defines the
            # `__setattr__` hook dispatches to it before any descriptor
            # lookup, the way CPython routes `c.a = v` through the hook
            # first and only then walks the descriptor protocol. The hook's
            # own value parameter type is the write's type, and the value
            # is checked against it; a write to a known field, an unknown
            # name and a property name all ride the same hook. A write to
            # `self.<field>` inside the hook body bypasses the hook (the
            # issue's contract), so the hook body can store without
            # re-entering itself; that store is a plain field write even
            # when the name is a property (the hook stands for CPython's
            # `object.__setattr__`, the descriptor bypass).
            owner, (hook_params, hook_ret) = hook
            want = tacc(hook_params[2], "type")
            value = self._expr(value_node, want)
            self._expect(report, tacc(value, "type"), want, target.attr)
            return _expr_node(
                self._setattr_hook_call(hook, obj, target.attr, value, span, report),
                span,
            )
        setter = self._property_setter(class_name, target.attr)
        if setter is not None:
            # D4a (issue #439): `c.a = v` on a class with a property setter
            # dispatches to the setter method, the way CPython's descriptor
            # protocol does. The setter's own parameter type is the write's
            # type, and the value is checked against it.
            owner, params, ret = setter
            if len(params) != 2:
                self.fail(target, "PS2002", f"{class_name}.{target.attr} setter takes one value")
            want = tacc(params[1], "type")
            value = self._expr(value_node, want)
            self._expect(report, tacc(value, "type"), want, target.attr)
            emit = self._setter_emit_owner(class_name, target.attr)
            return _expr_node(_function_call(f"cls.{emit}.{target.attr}.__set__", [obj, value], ret, span), span)
        runtime = self._class_runtime_attr(class_name, target.attr)
        if runtime is not None:
            # A data descriptor answers the write before any instance home
            # (CPython's type(obj).__set__ precedes the instance dict): the
            # protocol call is the whole write, and the object is the one
            # object the class body created.
            owner, attr_type = runtime
            dispatched = self._descriptor_write(
                owner, target.attr, attr_type, obj, value_node, class_name, span, report
            )
            if dispatched is not None:
                return dispatched
        field = next((item for item in tacc(info, "fields") if tacc(item, "name") == target.attr), None)
        if field is None:
            if tget(info, "method_kind", {}).get(target.attr) == "cached_property":
                # A write to a cached property (issue #440): CPython writes
                # into the instance `__dict__`, which shadows the descriptor.
                # pyscriptc has no instance dictionary, so the write has no
                # home and the name says so.
                self.fail(
                    target,
                    "PS2001",
                    f"{class_name}.{target.attr} is a cached property: the value lives in the "
                    "instance slot, and an instance-dictionary write is not lowered",
                )
            if tget(info, "method_kind", {}).get(target.attr) == "property":
                # A getter without a setter is CPython's AttributeError at
                # compile time: the write site names the property (D4a,
                # issue #439).
                self.fail(target, "PS2001", f"{class_name}.{target.attr} is a read-only property")
            self.fail(target, "PS2001", f"{class_name}.{target.attr} is not a field")
        value = self._expr(value_node, tacc(field, "type"))
        self._expect(report, tacc(value, "type"), tacc(field, "type"), target.attr)
        return _setattr_node(obj, target.attr, value, span)

    def _opt_payload(self, obj: dict[str, Any], attr: str, span: dict[str, Any]) -> dict[str, Any]:
        """The `_val` of a tagged optional cell, guarded like CPython's miss.

        `x.f` on a `T | None` cell raises AttributeError when the tag is
        unset; a set tag yields the payload the field lookup reads. A
        non-name object pins to a temp so the guard and the read see one
        evaluation.
        """
        typ = tacc(obj, "type")
        if _node_kind(obj) != "name":
            temp = self._temp("optattr")
            tset(self.locals, temp, typ)
            self.prelude.append(_assign(temp, obj, span))
            obj = _name(temp, typ, span)
        tag = _attr(obj, "_tag", {"kind": "bool"}, span)
        cond = _ir.unary("not", dict_to_node(tag), _ir.t_leaf("bool"), _mk_span(span))
        message = f"'NoneType' object has no attribute '{attr}'"
        raised = _ir.raise_stmt("AttributeError", _mk_span(span), -1, dict_to_node(_const_str(message, span)))
        self.prelude.append(_ir.if_stmt(cond, [dict_to_node(raised)], [], _mk_span(span)))
        return _attr(obj, "_val", tacc(typ, "elem"), span)

    def _set_display(self, node: ast.Set, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        if not node.elts:
            self.fail(node, "PS1001", "an empty set needs a set annotation")
        if any(isinstance(elt, ast.Starred) for elt in node.elts):
            self.fail(node, "PS2002", "set unpacking is not lowered")
        elem_expect = tacc(expect, "elem") if expect and tget(expect, "set") else None
        first = self._expr(node.elts[0], elem_expect)
        elem = tacc(first, "type")
        if _type_kind(elem) not in {"int", "str"}:
            self.fail(node, "PS2002", "set elements are int or str")
        typ = _ir.t_list(dict_to_type(elem), set_=True)
        if expect and tget(expect, "set"):
            self._expect(node, typ, expect, "set")
        dest = self._temp("set")
        tset(self.locals, dest, typ)
        self.prelude.append(_assign(dest, _list_empty_node(typ, span), span))
        self.prelude.extend(self._set_insert_stmts(_name(dest, typ, span), typ, first, span))
        for elt in node.elts[1:]:
            value = self._expr(elt, elem)
            if not types_equal(tacc(value, "type"), elem):
                self.fail(node, "PS1003", "set elements have one type")
            self.prelude.extend(self._set_insert_stmts(_name(dest, typ, span), typ, value, span))
        return _name(dest, typ, span)

    def _comp(
        self,
        node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
        span: dict[str, Any],
        expect: dict[str, Any] | None,
        pred: tuple[str, bool] | None = None,
    ) -> dict[str, Any]:
        # GeneratorExp lowers like ListComp: the elements materialize
        # eagerly into a list (the eager model documented for R24). A `pred`
        # pair (`all`/`any` over the comprehension) swaps the materialized
        # list for updates of the named bool accumulator.
        if isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            kind = "list"
        elif isinstance(node, ast.SetComp):
            kind = "set"
        else:
            kind = "dict"
        if pred is not None and kind != "list":
            self.fail(node, "PS2002", "all/any over a comprehension lowers a list or generator")
        if any(gen.is_async for gen in node.generators):
            self.fail(node, "PS2002", "async comprehensions are not lowered")
        for gen in node.generators:
            if isinstance(gen.target, (ast.Tuple, ast.List)):
                for elt in gen.target.elts:
                    if not isinstance(elt, ast.Name):
                        self.fail(elt, "PS2002", "for unpacks flat names")
            elif not isinstance(gen.target, ast.Name):
                self.fail(node, "PS2002", "for targets a single name")
        # Python scopes comprehension targets to the comprehension: a name
        # reused from the enclosing function is a distinct variable there,
        # so the desugar binds fresh names and rewrites the references
        # instead of colliding with the enclosing binding (issue #1627).
        mapping: dict[str, str] = {}
        for index, gen in enumerate(node.generators):
            if index > 0 and mapping:
                gen.iter = _CompTargetRenamer(mapping).visit(gen.iter)
            target_elts = gen.target.elts if isinstance(gen.target, (ast.Tuple, ast.List)) else [gen.target]
            for elt in target_elts:
                if isinstance(elt, ast.Name):
                    fresh = self._temp("compin")
                    mapping[elt.id] = fresh
                    elt.id = fresh
            if mapping:
                gen.ifs = [_CompTargetRenamer(mapping).visit(cond) for cond in gen.ifs]
        if mapping:
            renamer = _CompTargetRenamer(mapping)
            if isinstance(node, ast.DictComp):
                node.key = renamer.visit(node.key)
                node.value = renamer.visit(node.value)
            else:
                node.elt = renamer.visit(node.elt)
        dest = self._temp("comp")
        saved = (
            self.comp_elt,
            self.comp_key,
            self.comp_kind,
            self.comp_gens,
            self.comp_ifs,
            self.comp_dest,
            self.comp_init,
            self.comp_expect,
            self.comp_ready,
            self.comp_pred,
        )
        self.comp_elt = node.value if isinstance(node, ast.DictComp) else node.elt
        self.comp_key = node.key if isinstance(node, ast.DictComp) else None
        self.comp_kind = kind
        self.comp_gens = node.generators[1:]
        self.comp_ifs = node.generators[0].ifs
        self.comp_dest = dest
        self.comp_init = None
        self.comp_expect = expect
        self.comp_ready = False
        self.comp_pred = pred
        first = node.generators[0]
        loop = ast.For(target=first.target, iter=first.iter, body=[ast.Pass()], orelse=[], type_comment=None)
        ast.copy_location(loop, node)
        try:
            lowered = self._for(loop, span)
        finally:
            init = self.comp_init
            (
                self.comp_elt,
                self.comp_key,
                self.comp_kind,
                self.comp_gens,
                self.comp_ifs,
                self.comp_dest,
                self.comp_init,
                self.comp_expect,
                self.comp_ready,
                self.comp_pred,
            ) = saved
        if init is None:
            self.fail(node, "PS2002", f"{kind} comprehension is not lowered")
        self.prelude.append(init)
        self.prelude.extend(lowered)
        if pred is not None:
            return _name(pred[0], {"kind": "bool"}, span)
        return _name(dest, self.locals[dest], span)

    def _store_tuple_constant(self, name: str, node: ast.Tuple, stmt: ast.AST) -> None:
        if len(node.elts) < 1:
            self.fail(node, "PS2002", "tuples need at least one field")
        elems: list[dict[str, Any]] = []
        for elt in node.elts:
            value = self._module_fold(elt)
            if value is None:
                value = self._expr(elt)
            if _node_kind(value) != "const":
                self.fail(stmt, "PS2002", "a module assignment must be a constant")
            elems.append(value)
        typ = self._tuple_type([tacc(elem, "type") for elem in elems], node)
        self._store_constant(
            name, {"kind": "tuple-const", "elems": elems, "type": typ, "span": span_of(node, self.filename)}, stmt
        )

    def _is_none(self, node: ast.Compare, span: dict[str, Any], negated: bool) -> dict[str, Any]:
        left, right = node.left, node.comparators[0]
        # A process slot's `is None` is the unset flag. Every other None literal
        # is the existing == / != compare against none.
        if _is_none_expr(right):
            name = self._slot_read_name(left)
            if name is not None:
                return self._slot_is_unset(name, span, negated)
            return self._compare_none(node, self._expr(left), negated, span, none_on_left=False)
        if _is_none_expr(left):
            name = self._slot_read_name(right)
            if name is not None:
                return self._slot_is_unset(name, span, negated)
            return self._compare_none(node, self._expr(right), negated, span, none_on_left=True)
        return self._identity(node, span, negated)

    def _slot_read_name(self, node: ast.expr) -> str | None:
        if not isinstance(node, ast.Name) or node.id in self.locals:
            return None
        slot = self.global_slots.get(node.id)
        if slot is None or not tget(slot, "active"):
            return None
        return node.id

    def _reify_module_constant(self, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """The read-time expression for a stored module constant.

        Tuple fields are compile-time records, not IR expressions. Materialize
        them where the constant is read so a list of tuples can re-emit inside
        a function body without dangling module-scope temporaries.
        """
        kind = tget(value, "kind")
        if kind == "tuple-const":
            elems = [self._reify_module_constant(elem, span) for elem in tacc(value, "elems")]
            return tmerge(value, {"elems": elems, "span": span})
        if kind == "list":
            elems = [self._reify_module_constant(elem, span) for elem in tacc(value, "elems")]
            return tmerge(value, {"elems": elems, "span": span})
        if kind == "dict":
            pairs = [
                {
                    **pair,
                    "key": self._reify_module_constant(tacc(pair, "key"), span),
                    "value": self._reify_module_constant(tacc(pair, "value"), span),
                }
                for pair in tacc(value, "pairs")
            ]
            return tmerge(value, {"pairs": pairs, "span": span})
        return tmerge(value, {"span": span})

    def _materialize_tuple(
        self, elems: list[dict[str, Any]], span: dict[str, Any], node: ast.AST | None = None
    ) -> dict[str, Any]:
        typ = self._tuple_type([tacc(elem, "type") for elem in elems], node or ast.Pass())
        temp = self._temp("tuple")
        tset(self.locals, temp, typ)
        self.prelude.extend(_tuple_assign(temp, typ, elems, span))
        return _name(temp, typ, span)

    def _temp(self, hint: str) -> str:
        self.temp_n += 1
        return f".ps_{hint}_{self.temp_n}"
