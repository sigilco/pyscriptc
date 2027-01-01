"""Stdlib import binding and module dispatch for the lowerer.

Split out of `__init__.py` as the first E0 move commit. `Lowerer` composes
this mixin in. The area owns module call dispatch, `_resolve_module`, and the
fences that keep queued stdlib modules out of the IR. The import-binding
family (`_bind_import`, `_bind_from`, and their helpers) moved verbatim to
`lower._stdlib_bind`, which composes here as `StdlibBindMixin`.

Shared module-level helpers (`Fence`, `Binding`, `_package_base`,
`_is_none_expr`) live in `_core.py`; binding-side helpers shared with the
static-statement walk live in `_stdlib_shared.py`. The boundary calls in both
directions stay `self._method()` so the move is behavior-identical.
"""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Any, NoReturn

from pyscriptc import _irnode as _ir
from pyscriptc._irnode import t_class, t_leaf, t_list

# boxed:begin
from pyscriptc.boxed import (  # boxed:begin
    DEF_HANDLE_SYMBOL,
    INVOKE_SYMBOL,
    MOD_DEF_HANDLE_SYMBOL,
    island_class_type,
    island_handle_type,
)  # boxed:end
from pyscriptc.coro import enabled
from pyscriptc.ctfe import MISSING, const_value, evaluate_ast

# boxed:end
from pyscriptc.errors import span_of
from pyscriptc.ffitypes import is_handle_type, type_ir
from pyscriptc.ir import types_equal
from pyscriptc.lower._core import (
    _MISSING,
    Binding,
    Fence,
    _assign,
    _const_bool,
    _const_float,
    _const_int,
    _const_none,
    _const_str,
    _const_truthy,
    _is_none_expr,
    _make_const,
    _mk_span,
    _mk_type,
    _module_closed,
    _name,
    _op_text,
    _raw_const,
    _show,
    _type_kind,
    _type_rt,
    _uses_temp_names,
    module_needs_slot,
)
from pyscriptc.lower._misc_emit import _one_identity_note
from pyscriptc.lower._stdlib_bind import StdlibBindMixin
from pyscriptc.lower._stdlib_shared import _mod_call
from pyscriptc.restlower import alias_name, rest_call
from pyscriptc.restlower._gen_re import _re_call as _re_row_call
from pyscriptc.stdlib_queue import (
    ffi_manifests,
    wave_function,
)
from pyscriptc.stdmore import (
    PTR_CLASSES,
    REST_MODULES,
    member_callable,
    module_constant,
)
from pyscriptc.tacc import tacc, tget, thas, tmerge, tset, tupdate
from pyscriptc.tirserde import dict_to_node, dict_to_type

if TYPE_CHECKING:
    from pyscriptc.ffi_manifest import FfiManifest


# boxed:begin
def _island_handle(name: str) -> dict[str, Any]:
    """The opaque handle type of an island value (issue #553)."""
    return island_handle_type(name)


def _expr_stmt_node(expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The expr-statement node one dict-IR `{"kind": "expr", ...}` spells."""

    return _ir.expr_stmt(dict_to_node(expr), _mk_span(span))


def _try_stmt_node(body: list[dict[str, Any]], finalbody: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
    """The try/finally statement one dict-IR `{"kind": "try", ...}` spells."""

    return _ir.try_stmt(
        [dict_to_node(stmt) for stmt in body],
        [],
        _mk_span(span),
        None,
        [dict_to_node(stmt) for stmt in finalbody],
    )


def _const_str_node(value: str, span: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """The str-constant node one dict-IR `{"kind": "const", ...}` spells.

    The island keyword marshalling marks the const with extra keys the typed
    const record has no slot for, so the spelling keeps the dict whole.
    """

    node: dict[str, Any] = _ir.const_str(value, t_leaf("str"), _mk_span(span))
    if extra:
        tupdate(node, extra)
    return node


def _island_call_node(
    module: str,
    name: str,
    args: list[dict[str, Any]],
    typ: dict[str, Any],
    symbol: str,
    span: dict[str, Any],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The island call node: a typed call plus the island's extra keys.

    The island seam carries keys the typed call record has no slot for
    (`island`, `island_fn`, `island_npos`, `island_nkw`), so the typed node
    spells the call and the extras ride along on the dict.
    """

    node: dict[str, Any] = _ir.call(
        _ir.module_callee(module, name),
        [dict_to_node(arg) for arg in args],
        _mk_type(typ),
        _mk_span(span),
        symbol,
        "",
        -1,
    )
    if extra:
        tupdate(node, extra)
    return node


def _island_peek_handle(module: str, span: dict[str, Any]) -> dict[str, Any]:
    """The isolated island-module handle node the peek outside a scope reads."""

    return _ir.name_expr(
        f"<imod:{module}>",
        t_class(f"{module} module", "", None, False, False, True),
        _mk_span(span),
    )


def _set_list_literal(elems: list[dict[str, Any]], elem_kind: str, span: dict[str, Any]) -> dict[str, Any]:
    """The set-backed list node one dict-IR `{"kind": "list", "set": True}` spells."""

    return _ir.list_lit([dict_to_node(elem) for elem in elems], t_list(t_leaf(elem_kind), True), _mk_span(span))


# The `%ps.arg` kind codes the trampoline marshals (issue #553); they match
# `ps_island.c`.
_ISLAND_CODES = {"int": 1, "float": 2, "str": 3, "bool": 4, "list": 5, "bytes": 6, "handle": 7, "dict": 8}
_ISLAND_SCALARS = frozenset({"int", "float", "str", "bool", "bytes"})
# boxed:end


class StdlibDispatchMixin(StdlibBindMixin):
    def _accept_module_function(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, fences: list[Fence]) -> bool:
        """Module `@staticmethod` is the function the class decorator already emits.

        The call passes no instance. Other module decorators stay fenced.
        typing's `@overload` stubs erase (only the final undecorated
        implementation lowers); `@abstractmethod` erases off the list.
        """
        if any(self._erased_deco_name(d) == "overload" for d in fn.decorator_list):
            return False
        fn.decorator_list = [
            d for d in fn.decorator_list if self._erased_deco_name(d) is None and self._shadow_deco_name(d) is None
        ]
        if isinstance(fn, ast.AsyncFunctionDef) and not fn.decorator_list and enabled():
            # A module-level coroutine: the coro pass owns it (PS2002 fences
            # from its shape check already carry the precise message).
            return True
        if self._is_contextmanager_deco(fn) and enabled():
            # `@contextmanager`: the coro pass owns it (the generator frame
            # plus the `cm.<name>` wrapper).
            return True
        message = self._module_decorator_fence(fn)
        # boxed:begin
        if self.fallback_definitions and fn.decorator_list:
            # Any user decorator (whether it fences native above or waits
            # for the deferred pass below) runs island-side: the seed carries
            # the decorated source and CPython applies it, so the decorator
            # fences drop with the definition (issue #676). A generic def
            # stays native: its monomorphizations lower, and the planner's
            # generic rules must keep applying to it. The early AST check
            # mirrors the signature pass: a declared TypeVar name in an
            # annotation is generic before `sigs` exists.
            generic = any(
                isinstance(arg.annotation, ast.Name) and arg.annotation.id in self.typevars
                for arg in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
            )
            if not generic:
                self._boxed_island.add(fn.name)
        # boxed:end
        if message is None:
            if fn.decorator_list and not self._is_module_staticmethod(fn):
                # A user decorator wraps the function after the signature
                # pass: the def lowers normally, the wrap binds as a
                # callable global in the deferred pass. A decorator the wrap
                # pass cannot apply takes the advisory erase there
                # (divergence 54, issue #732); a synthesizing one keeps its
                # fence or its island route.
                self.deferred_module.append(fn)
            return True
        fences.append(Fence("PS2002", message, span_of(fn, self.filename), fn.name))
        return False

    def _is_module_staticmethod(self, fn: ast.FunctionDef) -> bool:
        return (
            len(fn.decorator_list) == 1
            and isinstance(fn.decorator_list[0], ast.Name)
            and fn.decorator_list[0].id == "staticmethod"
        )

    def _bind_ffi(self, name: str, bound: str) -> bool:
        """Bind a `--ffi` manifest module, or return False when it is not one.

        A manifest module binds like a lowered stdlib module (one synthetic
        import-table row, `.agents/docs/ffi/ffi-manifest.md` section 3). Without
        the manifest loaded the import falls through to the normal fence: the
        closed-table refusal with its lane hint stays today's behavior.
        """
        manifest = self._ffi_module(name)
        if manifest is None:
            return False
        self.bindings[bound or name] = Binding("module", name, "", False)
        return True

    def _ffi_module(self, name: str) -> FfiManifest | None:
        return ffi_manifests().get(name)

    def _ffi_call(self, node: ast.Call, span: dict[str, Any], module: str, attr: str) -> dict[str, Any]:
        """Lower a call into a `--ffi` manifest module against its `py` signature."""
        manifest = self._ffi_module(module)
        fn = manifest.function(attr) if manifest is not None else None
        if fn is None:
            self.fail(node, "PS2001", f"{module}.{attr} is not in the FFI manifest of {module}")
        slots = self._ffi_arg_slots(node, fn.params, f"{module}.{attr}")
        args: list[dict[str, Any]] = []
        consumed_locals: list[str] = []
        for index, param in enumerate(fn.params):
            arg_node = slots[index]
            if arg_node is None:
                # The omitted argument materializes its default at the call
                # site (issue #1343): the ABI call always carries the full
                # arity, so the thunk's signature never changes.
                args.append(self._ffi_default_arg(param, node, manifest))
                continue
            want = type_ir(param.type, manifest.handle_names)
            arg = self._expr(arg_node, want)
            if not types_equal(tacc(arg, "type"), want):
                if is_handle_type(tacc(arg, "type")) and is_handle_type(want):
                    # Both opaque, the values are bare pointers: refusing at
                    # the type is the only protection the ABI gives.
                    self.fail(
                        node,
                        "PS4012",
                        f"{module}.{attr} argument {param.name} expects the handle {tacc(want, 'name')}, "
                        f"not {_show(tacc(arg, 'type'))}",
                    )
                self.fail(node, "PS1003", f"{module}.{attr} argument {param.name} is {_show(tacc(arg, 'type'))}")
            # Ownership is per-argument: a consumed parameter must carry a
            # handle whose owner (the local it came from) dies with the call
            # (issue #224). Borrowed or unknown-origin handles pass as is.
            if param.name in fn.consumed_params():
                owner = tget(arg, "id") if tacc(arg, "kind") == "name" else None
                if owner is None:
                    self.fail(
                        node,
                        "PS4011",
                        f"{module}.{attr} consumes {param.name}; the argument must be a handle variable this "
                        "function owns, so the compiler can prove it is dead afterwards",
                    )
                if owner in self.borrowed_handles:
                    self.fail(
                        node,
                        "PS4011",
                        f"{owner} is borrowed here (it is a handle parameter or an alias of one), so this "
                        "function cannot consume it; the caller still owns the value",
                    )
                if owner not in self.handle_locals:
                    self.fail(
                        node,
                        "PS4011",
                        f"{module}.{attr} consumes {param.name}; the argument must be a handle variable this "
                        "function owns, so the compiler can prove it is dead afterwards",
                    )
                if owner in consumed_locals:
                    self.fail(node, "PS4011", f"{owner} is consumed twice in one call")
                consumed_locals.append(owner)
            args.append(arg)
        for owner in consumed_locals:
            # The consumed name is dead from here on: a later read fences
            # with PS4010 before the IR ever emits.
            del self.handle_locals[owner]
            self.consumed_handles.add(owner)
        want = self._ffi_want(fn.returns, manifest, node)
        if tget(want, "optional"):
            return self._ffi_optional_call(module, manifest, attr, args, want, fn.abi, span, fn.probe)
        return self._abi_call(module, attr, args, want, fn.abi, span)

    def _ffi_arg_slots(self, node: ast.Call, params: tuple[Any, ...], what: str) -> list[ast.expr | None]:
        """The call's arguments against the declared parameters, by slot.

        A keyword argument names a declared parameter (issue #1343): the
        slot fills from the keyword, a positional argument fills the next
        free slot, and an omitted parameter keeps its default. A keyword
        that names no parameter, a duplicate, or a `**kwargs` spread is
        refused: the manifest's signature is the whole contract.
        """
        slots: list[ast.expr | None] = [None] * len(params)
        names = [param.name for param in params]
        for index, arg_node in enumerate(node.args):
            if index >= len(params):
                self.fail(node, "PS2003", f"{what} expects {len(params)} argument(s)")
            tset(slots, index, arg_node)
        for kw in node.keywords:
            if kw.arg is None:
                self.fail(node, "PS2002", "a keyword spread is not lowered in an FFI call")
            if kw.arg not in names:
                self.fail(node, "PS2003", f"{what} got an unexpected keyword argument {kw.arg}")
            index = names.index(kw.arg)
            if slots[index] is not None:
                self.fail(node, "PS2003", f"{what} got {kw.arg} more than once")
            tset(slots, index, kw.value)
        for index, param in enumerate(params):
            if slots[index] is None and param.required:
                self.fail(node, "PS1003", f"{what} expects {len(params)} argument(s)")
        return slots

    def _ffi_method_call(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """Lower a method call on a `--ffi` handle against its `[[method]]` row.

        The receiver rides the ABI as argument 0; the declared arguments
        follow, typed and checked exactly like a module function's. The
        receiving handle is borrowed by the call: a method never consumes
        its receiver (a `consumes` row names a declared parameter, and the
        receiver is not one), so the caller keeps owning it.
        """
        assert isinstance(node.func, ast.Attribute)
        handle_name = str(tget(tacc(receiver, "type"), "name"))
        manifest = None
        module = ""
        for name, candidate in ffi_manifests().items():
            if handle_name in candidate.handle_names and handle_name in {method.handle for method in candidate.methods}:
                manifest = candidate
                module = name
                break
        if manifest is None:
            self.fail(node, "PS2001", f"{handle_name}.{node.func.attr} has no FFI manifest to lower against")
        method = manifest.methods_of(handle_name).get(node.func.attr)
        if method is None:
            self.fail(
                node,
                "PS2001",
                f"{handle_name}.{node.func.attr} is not in the FFI manifest of {module}",
            )
        self._reject_starred_kwargs(node)
        slots = self._ffi_arg_slots(node, method.params, f"{handle_name}.{method.name}")
        args: list[dict[str, Any]] = [receiver]
        consumed_locals: list[str] = []
        for index, param in enumerate(method.params):
            arg_node = slots[index]
            if arg_node is None:
                # The omitted defaulted argument materializes at the call
                # site (issue #1343): an empty list display for a list
                # parameter, the spelled constant for a scalar one. The
                # ABI call always carries the full arity, so the thunk's
                # signature never changes.
                args.append(self._ffi_default_arg(param, node, manifest))
                continue
            want = type_ir(param.type, manifest.handle_names)
            arg = self._expr(arg_node, want)
            if not types_equal(tacc(arg, "type"), want):
                if is_handle_type(tacc(arg, "type")) and is_handle_type(want):
                    self.fail(
                        node,
                        "PS4012",
                        f"{handle_name}.{method.name} argument {param.name} expects the handle {tacc(want, 'name')}, "
                        f"not {_show(tacc(arg, 'type'))}",
                    )
                self.fail(
                    node,
                    "PS1003",
                    f"{handle_name}.{method.name} argument {param.name} is {_show(tacc(arg, 'type'))}",
                )
            if param.name in method.consumed_params():
                owner = tget(arg, "id") if tacc(arg, "kind") == "name" else None
                if owner is None:
                    self.fail(
                        node,
                        "PS4011",
                        f"{handle_name}.{method.name} consumes {param.name}; the argument must be a handle "
                        "variable this function owns, so the compiler can prove it is dead afterwards",
                    )
                if owner in self.borrowed_handles:
                    self.fail(
                        node,
                        "PS4011",
                        f"{owner} is borrowed here (it is a handle parameter or an alias of one), so this "
                        f"function cannot consume it; the caller still owns the value",
                    )
                if owner not in self.handle_locals:
                    self.fail(
                        node,
                        "PS4011",
                        f"{handle_name}.{method.name} consumes {param.name}; the argument must be a handle "
                        "variable this function owns, so the compiler can prove it is dead afterwards",
                    )
                if owner in consumed_locals:
                    self.fail(node, "PS4011", f"{owner} is consumed twice in one call")
                consumed_locals.append(owner)
            args.append(arg)
        for owner in consumed_locals:
            del self.handle_locals[owner]
            self.consumed_handles.add(owner)
        if method.consumes_receiver:
            # The method takes its own receiver's life (issue #1343): the
            # receiver is dead after the call, so a later use is the PS4010
            # fence the ownership rule asks for.
            owner = tget(receiver, "id") if tacc(receiver, "kind") == "name" else None
            if owner is not None:
                if owner in self.borrowed_handles:
                    self.fail(
                        node,
                        "PS4011",
                        f"{owner} is borrowed here (it is a handle parameter or an alias of one), so this "
                        f"function cannot consume it; the caller still owns the value",
                    )
                if owner not in self.handle_locals:
                    self.fail(
                        node,
                        "PS4011",
                        f"{handle_name}.{method.name} consumes its receiver; the receiver must be a handle "
                        "variable this function owns, so the compiler can prove it is dead afterwards",
                    )
                del self.handle_locals[owner]
                self.consumed_handles.add(owner)
        # A method whose return is the receiving handle's own type returns
        # the receiver (a fluent shape); anything else is a fresh value.
        want = self._ffi_want(method.returns, manifest, node)
        if method.returns_handle() == handle_name:
            want = tacc(receiver, "type")
        if tget(want, "optional"):
            return self._ffi_optional_call(module, manifest, method.name, args, want, method.abi, span, method.probe)
        return self._abi_call(module, method.name, args, want, method.abi, span)

    def _ffi_want(self, type_name: str, manifest: FfiManifest, node: ast.AST) -> dict[str, Any]:
        """The IR type of a manifest type name, with the optional re-formed.

        The manifest spells an optional as `T | None`; the lowerer owns the
        opt_ cell's declaration, so the marked type dict is re-formed here
        through `_opt_type` (issue #1343).
        """
        want = type_ir(type_name, manifest.handle_names)
        if tget(want, "optional"):
            return self._opt_type(tacc(want, "elem"), node)
        return want

    def _ffi_empty_list(self, elem: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """The empty list display of the element type, the shape `_expr`
        builds for `[]` under an annotation."""
        made = _ir.list_lit([], _mk_type({"kind": "list", "elem": elem}), _mk_span(span))
        return made

    def _ffi_default_arg(self, param: Any, node: ast.AST, manifest: FfiManifest) -> dict[str, Any]:
        """The materialized default of one omitted FFI argument (issue #1343).

        The manifest spells a default as the literal the ABI expects. The
        list shape is the common one (`execute(sql)` with no params runs
        an empty bind), so it needs no spelling in the manifest: the empty
        display of the parameter's element type. A scalar default rides
        the manifest's `= <literal>` tail.
        """
        want = type_ir(param.type, manifest.handle_names)
        if tget(want, "optional"):
            want = self._opt_type(tacc(want, "elem"), node)
        span = span_of(node, self.filename)
        if tget(want, "kind") == "list":
            # The `...` default on a container parameter is the empty
            # display (issue #1343): `execute(sql)` runs an empty bind.
            return self._ffi_empty_list(tacc(want, "elem"), span)
        if tacc(want, "kind") == "int" and param.default is not None:
            return _const_int(int(param.default), span)
        if tacc(want, "kind") == "float" and param.default is not None:
            return _const_float(float(param.default), span)
        if tacc(want, "kind") == "bool" and param.default is not None:
            return _const_bool(param.default in ("True", "true", "1"), span)
        if tacc(want, "kind") == "str" and param.default is not None:
            return _const_str(param.default, span)
        if tacc(want, "kind") == "dynval" and param.default == "None":
            # The `object` arm's None default (issue #1343): the None arm
            # of the tagged dynamic value, the runtime's own call.
            return _ir.call(
                _ir.module_callee("builtins", "dyn.new"),
                [],
                dict_to_type(want),
                _mk_span(span),
                "ps_dyn_new_none",
                "",
                -1,
            )
        self.fail(node, "PS2003", f"the default of {param.name} is not a lowered literal")

    def _ffi_optional_call(
        self,
        module: str,
        manifest: Any,
        name: str,
        args: list[dict[str, Any]],
        want: dict[str, Any],
        symbol: str,
        span: dict[str, Any],
        probe_symbol: str = "",
    ) -> dict[str, Any]:
        """An FFI call whose return may be absent (issue #1343).

        The `T | None` return rides two thunks: a bool probe that says
        whether a value is there, and the make call that produces it. The
        lowerer boxes the result into the tagged optional cell the same way
        `re.search` does (a probe, then the make call fills the cell only
        when the probe hit), so the read site sees the ordinary
        `T | None` shape.

        The probe thunk is the manifest row's own `probe` symbol: the row
        names it, so the make call and the probe are one pair the manifest
        declares rather than two names the lowerer guesses.
        """
        elem = tacc(want, "elem")
        probe = probe_symbol or f"{symbol}_hit"
        opt = want
        res = self._opt_box(None, opt, span)
        dest = tacc(res, "id")
        hit = self._abi_call(module, name, args, {"kind": "bool"}, probe, span)
        made = self._abi_call(module, name, args, elem, symbol, span)
        tag = _ir.setattr_stmt(
            dict_to_node(_name(dest, opt, span)), "_tag", dict_to_node(_const_bool(True, span)), _mk_span(span)
        )
        val = _ir.setattr_stmt(dict_to_node(_name(dest, opt, span)), "_val", dict_to_node(made), _mk_span(span))
        self.prelude.append(_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))
        return res

    def _ffi_handle_attr(
        self, obj: dict[str, Any], handle_name: str, attr_name: str, span: dict[str, Any], node: ast.AST
    ) -> dict[str, Any] | None:
        """The manifest getter of one handle attribute, or None.

        The `[[attr]]` row names the type and the abi thunk; the read is
        one call whose only argument is the receiver (issue #1343). An
        attribute whose type is optional rides the probe/make pair, the
        same shape the optional return uses.
        """
        for name, manifest in ffi_manifests().items():
            if handle_name not in manifest.handle_names:
                continue
            attr = manifest.attrs_of(handle_name).get(attr_name)
            if attr is None:
                return None
            want = self._ffi_want(attr.type, manifest, node)
            if tget(want, "optional"):
                return self._ffi_optional_call(name, manifest, attr_name, [obj], want, attr.abi, span, attr.probe)
            return self._abi_call(name, attr_name, [obj], want, attr.abi, span)
        return None

    def _is_contextmanager_deco(self, fn: ast.FunctionDef) -> bool:
        """True when the function carries `contextlib.contextmanager`.

        The name alone is not enough: the decorator has to resolve to the
        stdlib member, so a local `contextmanager` function is not mistaken
        for it.
        """
        if len(fn.decorator_list) != 1:
            return False
        dec = fn.decorator_list[0]
        target = dec.func if isinstance(dec, ast.Call) and not dec.args and not dec.keywords else dec
        if isinstance(target, ast.Name):
            binding = self.bindings.get(target.id)
            return binding is not None and binding.module == "contextlib" and binding.attr == "contextmanager"
        if isinstance(target, ast.Attribute):
            resolved = self._resolve_module(target)
            return resolved is not None and resolved[1] == "contextlib" and resolved[2] == "contextmanager"
        return False

    def _own_handle(self, name: str, typ: dict[str, Any]) -> None:
        """Record that a local owns a manifest handle.

        Ownership is per-name and per-scope: a name bound to a handle value
        owns it until a consuming call takes it, or until the scope ends
        (where the `frees` symbol runs). A name already borrowed (a handle
        parameter, or an alias of one) stays a borrow: the value belongs to
        the caller, so neither the rebinding nor the scope exit frees it
        (issue #224). Rebinding the name drops the old ownership, so the old
        handle is not freed twice.
        """
        if not is_handle_type(typ):
            return
        if name in self.borrowed_handles:
            return
        tset(self.handle_locals, name, typ)
        self.consumed_handles.discard(name)

    def _rebind_handle(
        self, name: str, typ: dict[str, Any], value_node: ast.expr, span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """The free of a handle a rebinding drops, plus the new ownership.

        `r = other` replaces the value `r` holds. There is no refcounting
        (the design doc's rule), so the compiler frees the old handle at the
        rebinding point instead of leaking it (issue #224). A name that was
        never a handle has nothing to free, and `r = r` frees nothing: the
        value keeps its owner.

        A value copied from a borrowed name stays a borrow: `x = res` where
        `res` is a handle parameter aliases the caller's handle, so the
        scope exit must not free `x` (issue #224). The value the rebinding
        drops is still freed there: ownership of that one died with the
        rebinding, borrow or not.
        """
        old = self.handle_locals.get(name)
        borrowed_source = isinstance(value_node, ast.Name) and value_node.id in self.borrowed_handles
        self._own_handle(name, typ)
        if borrowed_source:
            # The new value is the caller's handle: `x` borrows it too.
            self.borrowed_handles.add(name)
            self.handle_locals.pop(name, None)
        if old is None or (isinstance(value_node, ast.Name) and value_node.id == name):
            return []
        return [_expr_stmt_node(self._free_call(name, old, span), span)]

    def _rebind_order(
        self,
        target: str,
        value: dict[str, Any],
        value_node: ast.expr,
        dropped: list[dict[str, Any]],
        span: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """The rebind sequence in ownership-correct order (issue #2084).

        `f = expr` where expr never reads `f`: the free of the dropped
        binding runs first and the assign overwrites after - the order the
        rebind sites always emitted, correct because nothing in the new
        value depends on the old. When the right-hand side does read the
        name being rebound, that order frees the handle before the read and
        the consumer gets a dangling pointer. The sound sequence evaluates
        the new value into a temporary first, frees the old binding, then
        rebinds. The temp name carries `$` so no python identifier can
        collide with it, and the span position so two rebinds can never
        share one.
        """
        if not dropped or not any(isinstance(sub, ast.Name) and sub.id == target for sub in ast.walk(value_node)):
            return [*dropped, _assign(target, value, span)]
        tmp = "rebind$" + target + "$" + str(tacc(span, "line")) + "$" + str(tacc(span, "col"))
        # The emitter allocates slots from the locals table: the temp is a
        # local like any other, invisible to the source only by its name.
        tset(self.locals, tmp, tacc(value, "type"))
        return [
            _assign(tmp, value, span),
            *dropped,
            _assign(target, _name(tmp, tacc(value, "type"), span), span),
        ]

    def _free_call(self, name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """The IR call that releases one owned handle.

        The free rides the manifest's own consuming thunk: the `[[fn]]` that
        declares `consumes` for this handle type is the one whose abi thunk
        releases it (the design doc's `frees` symbol is what that thunk
        calls, not what the compiler calls). Without such a thunk there is
        nothing to call, and the compiler refuses the program (PS4013)
        rather than leak the handle silently.
        """
        # boxed:begin
        if tget(typ, "island"):
            # The island handle's ownership ends at the seam: one trampoline
            # free releases the island object (issue #553).
            return self._abi_call("island", "free", [_name(name, typ, span)], {"kind": "none"}, "ps_island_free", span)
        # boxed:end
        module, fn = self._consuming_fn(tacc(typ, "name"))
        if fn is None:
            self.fail(
                ast.Pass(),
                "PS4013",
                f"the handle {tacc(typ, 'name')} has no consuming function in its manifest, so scope-exit free "
                "has nothing to call; declare a [[fn]] with consumes = [this handle]",
            )
        arg = _name(name, typ, span)
        return self._abi_call(module, fn.name, [arg], {"kind": "none"}, fn.abi, span)

    def _consuming_fn(self, handle: str) -> tuple[str, Any] | None:
        """The manifest function that consumes this handle type, if one exists.

        A handle method may consume too: the `[[method]]` that declares the
        receiving handle in `consumes` is the free (issue #1343), the shape
        `Cursor.close` owns. A module `[[fn]]` wins when both declare it.
        """
        for module, manifest in ffi_manifests().items():
            for fn in manifest.functions:
                if any(ref.handle == handle for ref in fn.consumes):
                    return module, fn
        for module, manifest in ffi_manifests().items():
            for method in manifest.methods:
                if method.handles_consumption(handle):
                    return module, method
        return None

    def _scope_exit_frees(self, body: list[dict[str, Any]], span: dict[str, Any]) -> list[dict[str, Any]]:
        """Wrap a body so owned handles free on every exit path.

        The IR has no per-scope destructor, so the free rides `try`/`finally`
        semantics: the body becomes the try body and the frees the
        finalbody, which the emitter runs on the normal path and on every
        propagation path (issue #224). A handle the scope still owns and
        did not return frees here; a consumed one already went with its
        call, a returned one belongs to the caller, and a borrowed one
        (a handle parameter or an alias of one) stays the caller's.
        """
        owned = [
            (name, typ)
            for name, typ in self.handle_locals.items()
            if name not in self.consumed_handles
            and name not in self.returned_handles
            and name not in self.borrowed_handles
        ]
        if not owned:
            return body
        frees = [_expr_stmt_node(self._free_call(name, typ, span), span) for name, typ in owned]
        return [_try_stmt_node(body, frees, span)]

    def _module_decorator_fence(self, fn: ast.FunctionDef) -> str | None:
        if not fn.decorator_list:
            return None
        if len(fn.decorator_list) != 1:
            # A stack of user decorators defers to the same wrap pass a
            # single one does (`_bind_callable_global` applies them
            # bottom-up). Under the fallback tier the island seed owns the
            # decorated source, so the stack keeps its fence there. A
            # builtin spelling anywhere in the stack keeps the stacked
            # fence: `staticmethod` is not a lowered callable.
            if self.fallback_definitions:
                return "stacked decorators are not lowered"
            for dec in fn.decorator_list:
                if (isinstance(dec, ast.Name) and dec.id in {"staticmethod", "property", "classmethod"}) or (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Name)
                    and dec.func.id in {"staticmethod", "property", "classmethod"}
                ):
                    return "stacked decorators are not lowered"
            return None
        dec = fn.decorator_list[0]
        if isinstance(dec, ast.Name):
            if dec.id == "staticmethod":
                return None
            if dec.id == "property":
                return "a module property is not lowered"
            if dec.id == "classmethod":
                return "a module classmethod is not lowered"
            return None
        if (
            isinstance(dec, ast.Call)
            and isinstance(dec.func, ast.Name)
            and dec.func.id in {"staticmethod", "property", "classmethod"}
        ):
            return "a decorator expression is not lowered"
        return None

    def _logging_basic_config(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """logging.basicConfig(level=..., format=...) — the mass-market root configuration.

        CPython spells every parameter as a keyword; the closed surface takes
        `level` as any int expression and `format` as a str constant whose
        keys compile-time validation admits (levelname, name, message,
        asctime, plus %% for a literal percent). The first call wins,
        mirroring the no-op once the root logger carries a handler; the
        filename/filemode/encoding/force/handlers spellings fence.
        """
        if node.args:
            self.fail(node, "PS2003", "logging.basicConfig is keyword-only")
        level: dict[str, Any] | None = None
        # CPython defaults the basicConfig formatter to BASIC_FORMAT — the
        # last-resort bare message only applies before any configuration.
        fmt = "%(levelname)s:%(name)s:%(message)s"
        seen: set[str] = set()
        for keyword in node.keywords:
            if keyword.arg is None:
                self.fail(node, "PS2002", "a keyword spread is not lowered in logging.basicConfig")
            if keyword.arg in seen:
                self.fail(node, "PS2003", f"logging.basicConfig got a duplicate keyword {keyword.arg}")
            seen.add(keyword.arg)
            if keyword.arg == "level":
                level = self._expr(keyword.value)
                if tacc(tacc(level, "type"), "kind") != "int":
                    self.fail(keyword.value, "PS1003", "level is " + _show(tacc(level, "type")) + ", expected int")
            elif keyword.arg == "format":
                if not (isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str)):
                    self.fail(keyword.value, "PS2001", "logging.basicConfig format is a str constant")
                fmt = keyword.value.value
                self._logging_format_check(node, fmt)
            else:
                self.fail(node, "PS2003", f"logging.basicConfig lowers level and format only, not {keyword.arg}")
        args = [
            level if level is not None else _const_int(-1, span),
            _const_str(fmt, span),
        ]
        expr = _mod_call("logging", "basicConfig", args, {"kind": "none"}, span)
        tset(expr, "symbol", "ps_log_basic_config")
        return expr

    def _logging_format_check(self, node: ast.Call, fmt: str) -> None:
        allowed = {"levelname", "name", "message", "asctime"}
        i = 0
        while i < len(fmt):
            if fmt[i] != "%":
                i += 1
                continue
            if i + 1 < len(fmt) and fmt[i + 1] == "%":
                i += 2
                continue
            if i + 1 < len(fmt) and fmt[i + 1] == "(":
                close = fmt.find(")", i + 2)
                if close != -1 and close + 1 < len(fmt) and fmt[close + 1] == "s":
                    key = fmt[i + 2 : close]
                    if key in allowed:
                        i = close + 2
                        continue
                    self.fail(
                        node,
                        "PS2001",
                        f"logging format key {key} is not lowered; use levelname, name, message or asctime",
                    )
            self.fail(node, "PS2001", "logging format conversions are %(name)s keys or %% only")

    def _module_call(
        self,
        node: ast.Call,
        span: dict[str, Any],
        module: str,
        attr: str,
        expect: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if self._ffi_module(module) is not None:
            return self._ffi_call(node, span, module, attr)
        if module == "enum" and attr == "auto":
            # enum.auto only lowers as an enum body member; a call anywhere
            # else has no enum to draw its counter from.
            self.fail(node, "PS2001", "enum.auto is only lowered inside an enum")
        if module == "math":
            if attr == "isclose":
                return self._math_isclose(node, span)
            self._reject_keywords(node)
            if attr == "gcd":
                return self._math_gcd(node, span)
            if attr in {"dist", "sumprod"}:
                return self._math_rest_call(node, span, attr)
            if attr == "log":
                return self._math_log_call(node, span)
            if attr == "fsum":
                return self._math_fsum(node, span)
            if attr == "prod":
                return self._math_prod(node, span)
            return self._math_call(node, span, attr)
        if module == "bisect":
            from pyscriptc.restlower._bisect import _bisect

            return _bisect(self, node, span, attr)
        if module == "sys" and attr in {"stdout.reconfigure", "stderr.reconfigure"}:
            if node.args:
                self.fail(node, "PS2003", f"sys.{attr} accepts keyword arguments only")
            for keyword in node.keywords:
                if (
                    keyword.arg != "errors"
                    or not isinstance(keyword.value, ast.Constant)
                    or not isinstance(keyword.value.value, str)
                ):
                    self.fail(node, "PS2003", f"sys.{attr} lowers only errors as a str constant")
                if keyword.value.value not in {"strict", "ignore", "replace"}:
                    self.fail(node, "PS2001", f"sys.{attr} errors is strict, ignore, or replace")
            # The lowered stdout/stderr path writes the str's UTF-8 bytes
            # directly, so no encode step exists for the error handler to
            # change. Reconfiguring it is therefore a semantic no-op.
            return _const_none(span)
        if module == "logging" and attr == "basicConfig":
            return self._logging_basic_config(node, span)
        if module in REST_MODULES:
            return rest_call(self, node, span, module, attr, expect)
        if module == "json" and attr == "loads":
            self._reject_keywords(node)
            return self._json_loads(node, span, expect)
        if module == "json" and attr == "load":
            return self._json_load(node, span, expect)
        if module == "json" and attr == "dump":
            return self._json_dump(node, span)
        if module == "json" and attr == "dumps":
            return self._json_dumps(node, span)
        if module == "struct" and attr in {"pack", "unpack", "calcsize", "unpack_from"}:
            self._reject_keywords(node)
            return self._struct_call(node, span, attr)
        if module == "re" and attr in {"escape", "compile", "sub", "split", "search", "match", "fullmatch"}:
            return _re_row_call(self, node, span, attr)
        if module == "re" and attr == "findall":
            ret, symbol = self._group_tuple(node, node.args[0] if node.args else None)
            expr = self._fixed_call(node, span, module, attr, wave_function(module, attr))
            tset(expr, "type", ret)
            if symbol:
                tset(expr, "symbol", symbol)
            return expr
        if module == "re" and attr == "finditer":
            return self._re_finditer(node, span)
        if module == "re" and attr == "subn":
            return self._re_subn(node, span)
        spec = wave_function(module, attr)
        if spec is None:
            self.fail(node, "PS2001", f"{module}.{attr} is not in the lowered subset of {module}")
        return self._fixed_call(node, span, module, attr, spec)

    # boxed:begin
    def _island_check_arg(self, node: ast.AST, arg: dict[str, Any]) -> None:
        typ = tacc(arg, "type")
        if tget(typ, "island"):
            return
        if tacc(typ, "kind") in _ISLAND_SCALARS:
            return
        if tacc(typ, "kind") == "none":
            return
        if tacc(typ, "kind") == "list":
            elem = tget(typ, "elem") or {}
            if tget(elem, "island") or tget(elem, "kind") in _ISLAND_SCALARS:
                return
            if tget(elem, "kind") == "list":
                # Nested lists marshal recursively (numpy 2-D construction is
                # the shape that matters): every nesting level down to the
                # scalar leaf checks the same rule.
                def leaf_ok(inner: dict[str, Any]) -> bool:
                    inner_elem = tget(inner, "elem") or {}
                    if tget(inner_elem, "island") or tget(inner_elem, "kind") in _ISLAND_SCALARS:
                        return True
                    if tget(inner_elem, "kind") == "list":
                        return leaf_ok(inner_elem)
                    return False

                if leaf_ok(elem):
                    return
            self.fail(node, "PS1003", "island list arguments carry int, float, str, bytes or bool elements")
        if tacc(typ, "kind") == "dict":
            key_t = tget(typ, "key") or {}
            val_t = tget(typ, "value") or {}
            if tget(key_t, "kind") in _ISLAND_SCALARS and tget(val_t, "kind") in _ISLAND_SCALARS:
                return
            self.fail(node, "PS1003", "island dict arguments carry scalar key and value elements")
        self.fail(node, "PS1003", f"island cannot marshal {_show(typ)}")

    def _island_args(self, node: ast.Call, span: dict[str, Any]) -> tuple[list[dict[str, Any]], int, int]:
        pos_args: list[dict[str, Any]] = []
        for arg_node in node.args:
            if isinstance(arg_node, ast.Starred):
                arg = self._expr(arg_node.value)
                self._island_check_arg(arg_node, arg)
                if tacc(tacc(arg, "type"), "kind") != "list" and not tget(tacc(arg, "type"), "island"):
                    self.fail(arg_node, "PS1003", f"starred argument must be list, got {_show(tacc(arg, 'type'))}")
                pos_args.append(tmerge(arg, {"island_starred": True}))
            else:
                arg = self._expr(arg_node)
                self._island_check_arg(arg_node, arg)
                pos_args.append(arg)

        kw_args: list[dict[str, Any]] = []
        for kw in node.keywords:
            if kw.arg is not None:
                val = self._expr(kw.value)
                self._island_check_arg(kw, val)
                key = _const_str_node(kw.arg, span)
                kw_args.extend([key, val])
            else:
                val = self._expr(kw.value)
                self._island_check_arg(kw, val)
                if tacc(tacc(val, "type"), "kind") != "dict" and not tget(tacc(val, "type"), "island"):
                    self.fail(kw, "PS1003", f"**kwargs argument must be dict, got {_show(tacc(val, 'type'))}")
                if tacc(tacc(val, "type"), "kind") == "dict":
                    key_t = tget(tacc(val, "type"), "key") or {}
                    if tget(key_t, "kind") != "str":
                        self.fail(kw, "PS1003", f"**kwargs keys must be str, got {_show(key_t)}")
                marker = _const_str_node("", span, {"island_kwargs": True})
                kw_args.extend([marker, val])

        all_args = [*pos_args, *kw_args]
        return all_args, len(pos_args), len(node.keywords)

    def _island_module_handle(self, module: str, span: dict[str, Any]) -> dict[str, Any]:
        """The hidden local that owns one imported island module.

        The import runs once per function scope, in the statement prelude;
        the handle joins `handle_locals`, so the scope-exit free releases it
        like any other island value (issue #553).

        A peek outside a lowering scope (the boxed top-level probe, the
        call-site pin pass, issues #650 and #643) has nowhere to put the
        import: the peeked type is all the caller needs, so this returns an
        isolated handle node instead of raising `KeyError` on the missing
        hidden local.

        A mapping entry whose hidden local is not in the active `locals`
        belongs to a scope that already ended (the closure scope of
        `_build_callable` swaps `locals` without swapping `island_modules`,
        so a nested def re-enters the outer scope's module handle). The
        stale entry is dropped and the handle is bound again in the active
        scope, so the nested scope owns its own import (issue #702).
        """
        # boxed:begin
        name = self.island_modules.get(module)
        if name is not None and name not in self.locals:
            # The scope that owned this handle is gone: the hidden local is
            # not a local here, so the entry is stale re-entry across
            # scopes (issue #702). Bind a fresh handle in this scope.
            del self.island_modules[module]
            name = None
        if name is None and self.peeking:
            # The peek (issues #650, #643) runs outside a lowering scope: no
            # prelude to hold the import, no scope exit to free the handle.
            # The peeked type is all the caller needs, so return an isolated
            # handle node instead of binding a hidden local.
            return _island_peek_handle(module, span)
        if name is None:
            name = self._temp("imod").replace(".", "_")
            typ = _island_handle(f"{module} module")
            tset(self.locals, name, typ)
            call = self._abi_call(
                module,
                "import",
                [_const_str_node(module, span)],
                typ,
                "ps_island_import",
                span,
            )
            self.prelude.append(_assign(name, call, span))
            self._own_handle(name, typ)
            tset(self.island_modules, module, name)
        return _name(name, self.locals[name], span)
        # boxed:end

    def _island_validate_expect(self, node: ast.AST, expect: dict[str, Any]) -> None:
        if tget(expect, "island"):
            return
        opt_note = "island cannot unmarshal Optional; typed idiom: return a default scalar or handle None on the island"
        idiom_note = "typed idiom: use int, float, bool, str, bytes, list or dict of scalars across the island boundary"
        if tget(expect, "optional"):
            self.fail(node, "PS1003", opt_note)
        kind = tget(expect, "kind")
        is_tuple = (
            kind == "tuple"
            or tget(expect, "label", "").startswith("tuple[")
            or (kind == "class" and bool(tget(self.classes.get(tget(expect, "name", ""), {}), "tuple")))
        )
        if is_tuple:
            self.fail(
                node,
                "PS1003",
                "island cannot unmarshal tuple; typed idiom: use list[T] to cross the island boundary",
            )
        if kind in _ISLAND_SCALARS:
            return
        if kind == "list":
            elem = tget(expect, "elem") or {}
            elem_tuple = (
                tget(elem, "kind") == "tuple"
                or tget(elem, "label", "").startswith("tuple[")
                or (tget(elem, "kind") == "class" and bool(tget(self.classes.get(tget(elem, "name", ""), {}), "tuple")))
            )
            if elem_tuple:
                self.fail(
                    node,
                    "PS1003",
                    "island cannot unmarshal tuple; typed idiom: use list[T] to cross the island boundary",
                )
            if tget(elem, "optional"):
                self.fail(node, "PS1003", opt_note)
            if tget(elem, "kind") in _ISLAND_SCALARS:
                return
            if tget(elem, "kind") == "list":
                # Nested lists unmarshal through the same recursive pad the
                # marshalling direction uses; the leaf level must be scalar,
                # which is exactly the shape numpy 2-D tolist answers.
                def leaf_scalar(inner: dict[str, Any]) -> bool:
                    inner_elem = tget(inner, "elem") or {}
                    if tget(inner_elem, "optional"):
                        return False
                    if tget(inner_elem, "kind") in _ISLAND_SCALARS:
                        return True
                    if tget(inner_elem, "kind") == "list":
                        return leaf_scalar(inner_elem)
                    return False

                if leaf_scalar(elem):
                    return
            self.fail(node, "PS1003", f"island cannot unmarshal {_show(expect)}; {idiom_note}")
        if kind == "dict":
            key_t = tget(expect, "key") or {}
            val_t = tget(expect, "value") or {}
            if tget(key_t, "kind") in _ISLAND_SCALARS and tget(val_t, "kind") in _ISLAND_SCALARS:
                return
            self.fail(node, "PS1003", f"island cannot unmarshal {_show(expect)}; {idiom_note}")
        self.fail(node, "PS1003", f"island cannot unmarshal {_show(expect)}; {idiom_note}")

    # boxed:begin
    def _island_floor_call(
        self, node: ast.Call, span: dict[str, Any], module: str, name: str, expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`helper(x)` where `helper` rides another module's island floor.

        The per-module plane split: the same marshalling and `want`
        unboxing as `_island_fn_call`, with the defining module's name in
        front of the callee key (`ps_island_mod_fn_invoke`). The caller
        stays native; the arguments cross as copies (the seam is
        copy-in), the result unboxes through `want` like the
        single-namespace trampoline.
        """
        marshalled, npos, nkw = self._island_args(node, span)
        call_expr: dict[str, Any] = _island_call_node(
            "island",
            name,
            marshalled,
            _island_handle(f"{module}.{name}()"),
            INVOKE_SYMBOL,
            span,
            {"island_fn": {"name": name, "module": module}, "island_npos": npos, "island_nkw": nkw},
        )
        if expect is not None and not tget(expect, "island"):
            self._island_validate_expect(node, expect)
            tset(call_expr, "type", expect)
            tset(tacc(call_expr, "island_fn"), "want", expect)
        return call_expr

    def _island_floor_class_handle(
        self, local_name: str, module: str, name: str, span: dict[str, Any]
    ) -> dict[str, Any]:
        """`Cls` of another module as a value: a handle from its namespace.

        The class object lives in the defining module's island namespace;
        `ps_island_mod_def_handle(mod, name)` returns a new reference to it,
        the namespaced shape of `ps_island_def_handle` (issue #628). The
        hidden local owns the reference for the scope like the in-module
        handle does.
        """
        local = self.island_class_handles.get(local_name)
        if local is not None and local not in self.locals:
            del self.island_class_handles[local_name]
            local = None
        if local is None:
            local = self._temp("icls").replace(".", "_")
            typ = island_class_type(f"{module}.{name}")
            tset(self.locals, local, typ)
            call = self._abi_call(module, name, [], typ, MOD_DEF_HANDLE_SYMBOL, span)
            tset(call, "island_mod_def", {"module": module, "name": name})
            self.prelude.append(_assign(local, call, span))
            self._own_handle(local, typ)
            tset(self.island_class_handles, local_name, local)
        return _name(local, self.locals[local], span)

    def _island_floor_class_call(
        self, node: ast.Call, span: dict[str, Any], module: str, name: str, expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`Cls(...)` where `Cls` rides another module's island floor.

        The class object lives in the defining module's island namespace,
        where it is callable, so the instantiation is the same namespaced
        trampoline as `_island_floor_call` with the class name as the callee
        key. The instance is an opaque handle of the class's own type (the
        class's spelling carries the defining module, issue #628).
        """
        marshalled, npos, nkw = self._island_args(node, span)
        call_expr: dict[str, Any] = _island_call_node(
            "island",
            name,
            marshalled,
            island_class_type(f"{module}.{name}"),
            INVOKE_SYMBOL,
            span,
            {"island_fn": {"name": name, "module": module}, "island_npos": npos, "island_nkw": nkw},
        )
        if expect is not None and not tget(expect, "island"):
            self._island_validate_expect(node, expect)
            tset(call_expr, "type", expect)
            tset(tacc(call_expr, "island_fn"), "want", expect)
        return call_expr

    def _island_fn_call(
        self, node: ast.Call, span: dict[str, Any], name: str, expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`helper(x)`: a call to a fenced definition the planner routed to
        the island (issue #612).

        The fence the body produced dropped out of the module fence list, so
        the caller needs this call to lower instead. The result is an opaque
        handle when the call site has no expectation; `_expr`'s unmarshal
        pass (issue #602) unwraps it into an annotated destination through
        the `want` mechanism. An island function calling a compiled sibling
        stays fenced in this stage (Decision B): that call never reaches
        here because the sibling fence already routed the caller itself.
        """
        if self.function is not None and self.function in self.island_fns:
            self.fail(
                node,
                "PS2002",
                f"{self.function} runs on the island and cannot call the compiled function "
                f"{name}: the island-to-compiled seam is the `--emit binding` surface",
            )
        marshalled, npos, nkw = self._island_args(node, span)
        # An island class instantiation returns the class's one handle type,
        # so the destination annotation proves the same type (issue #628).
        result_type = island_class_type(name) if name in self.island_classes else _island_handle(f"{name}()")
        island_fn: dict[str, Any] = {"name": name}
        # The per-module plane split: the single island namespace does not
        # exist (every module's floor is its own namespace), so the call
        # names the owning module and rides the namespaced trampoline.
        if self._boxed_plane_split and self.module_name:
            tset(island_fn, "module", self.module_name)
        call_expr: dict[str, Any] = _island_call_node(
            "island",
            name,
            marshalled,
            result_type,
            INVOKE_SYMBOL,
            span,
            {"island_fn": island_fn, "island_npos": npos, "island_nkw": nkw},
        )
        if expect is not None and not tget(expect, "island"):
            self._island_validate_expect(node, expect)
            tset(call_expr, "type", expect)
            tset(tacc(call_expr, "island_fn"), "want", expect)
        return call_expr

    def _island_class_handle(self, name: str, span: dict[str, Any]) -> dict[str, Any]:
        """`Version` as a value: a handle to the island's class object (issue #628).

        A class-level attribute read and a class object taken as a value need
        the object itself, which is what `ps_island_def_handle` returns. The
        hidden local owns the reference for the scope, exactly like an island
        module handle, so the scope exit frees it.
        """
        local = self.island_class_handles.get(name)
        if local is not None and local not in self.locals:
            # Stale cross-scope re-entry (issue #702, same shape as the
            # module handle): the owning scope ended, so bind fresh here.
            del self.island_class_handles[name]
            local = None
        if local is None:
            local = self._temp("icls").replace(".", "_")
            typ = island_class_type(name)
            tset(self.locals, local, typ)
            if self._boxed_plane_split and self.module_name:
                # The per-module plane split: the class object lives in this
                # module's own island namespace, so the handle is fetched
                # through the namespaced trampoline.
                call = self._abi_call(self.module_name, name, [], typ, MOD_DEF_HANDLE_SYMBOL, span)
                tset(call, "island_mod_def", {"module": self.module_name, "name": name})
            else:
                call = self._abi_call("island", name, [], typ, DEF_HANDLE_SYMBOL, span)
                tset(call, "island", {"name": name})
                tset(call, "island_def", {"name": name})
            self.prelude.append(_assign(local, call, span))
            self._own_handle(local, typ)
            tset(self.island_class_handles, name, local)
        return _name(local, self.locals[local], span)

    # boxed:end

    def _island_call(
        self, node: ast.Call, span: dict[str, Any], module: str, attr: str, expect: dict[str, Any] | None
    ) -> dict[str, Any]:
        """`requests.get(...)`: a trampoline call on the imported module handle."""
        marshalled, npos, nkw = self._island_args(node, span)
        args = [self._island_module_handle(module, span), *marshalled]
        call_expr: dict[str, Any] = _island_call_node(
            module,
            attr,
            args,
            _island_handle(f"{module}.{attr}()"),
            "ps_island_call",
            span,
            {"island": {"name": attr}, "island_npos": npos, "island_nkw": nkw},
        )
        if expect is not None and not tget(expect, "island"):
            self._island_validate_expect(node, expect)
            tset(call_expr, "type", expect)
            tset(tacc(call_expr, "island"), "want", expect)
        return call_expr

    _ISLAND_OPERATOR_NAMES: dict[type, str] = {}

    def _island_operator_invoke(
        self,
        node: ast.AST,
        fname: str,
        operands: list[dict[str, Any]],
        span: dict[str, Any],
        expect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """`operator.add(a, b)` on the island: the operator module's functions
        are the abstract-object protocol itself, so invoking them island-side
        reproduces CPython operator semantics exactly - both arms of the
        reflected dispatch, the ndarray elementwise paths, everything. Zero
        new runtime machinery: the module handle and the invoke trampoline
        are the same ones module calls already ride."""
        return self._island_module_invoke(node, "operator", fname, operands, span, expect)

    def _island_module_invoke(
        self,
        node: ast.AST,
        module: str,
        fname: str,
        operands: list[dict[str, Any]],
        span: dict[str, Any],
        expect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        args = [self._island_module_handle(module, span), *operands]
        call_expr: dict[str, Any] = _island_call_node(
            module,
            fname,
            args,
            _island_handle(f"operator.{fname}()"),
            "ps_island_call",
            span,
            {"island": {"name": fname}, "island_npos": len(operands), "island_nkw": 0},
        )
        if expect is not None and not tget(expect, "island"):
            self._island_validate_expect(node, expect)
            tset(call_expr, "type", expect)
            island_meta = tacc(call_expr, "island")
            if isinstance(island_meta, dict):
                island_meta["want"] = expect
        return call_expr

    def _island_binop(
        self, node: ast.BinOp, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        op = type(node.op)
        fname = {
            ast.Add: "add",
            ast.Sub: "sub",
            ast.Mult: "mul",
            ast.MatMult: "matmul",
            ast.Div: "truediv",
            ast.FloorDiv: "floordiv",
            ast.Mod: "mod",
            ast.Pow: "pow",
            ast.BitOr: "or_",
            ast.BitAnd: "and_",
            ast.BitXor: "xor",
            ast.LShift: "lshift",
            ast.RShift: "rshift",
        }.get(op)
        if fname is None:
            self.fail(node, "PS2004", f"{_op_text(node.op)} on island objects is not lowered")
        self._island_check_arg(node, left)
        self._island_check_arg(node, right)
        return self._island_operator_invoke(node, fname, [left, right], span)

    def _island_method_call(
        self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any], expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`response.raise_for_status(...)`: a trampoline call on one handle."""
        assert isinstance(node.func, ast.Attribute)
        attr = node.func.attr
        marshalled, npos, nkw = self._island_args(node, span)
        args = [receiver, *marshalled]
        call_expr: dict[str, Any] = _island_call_node(
            tget(tacc(receiver, "type"), "name", "island"),
            attr,
            args,
            _island_handle(f"{tget(tacc(receiver, 'type'), 'name', 'island')}.{attr}()"),
            "ps_island_call",
            span,
            {"island": {"name": attr}, "island_npos": npos, "island_nkw": nkw},
        )
        if expect is not None and not tget(expect, "island"):
            self._island_validate_expect(node, expect)
            tset(call_expr, "type", expect)
            tset(tacc(call_expr, "island"), "want", expect)
        return call_expr

    def _island_str_convert(self, receiver: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """str(arr) of an island handle: the `__str__` invoke island-side.

        object.__str__ falls back to the type's __repr__ exactly the way
        CPython's str() does, so `arr.__str__()` island-side IS str(arr).
        The result is a str by definition, so the want unmarshalling is
        forced whatever the destination annotation says - print(arr) and
        bare str(arr) both need the native text, never the handle.
        """
        str_type = t_leaf("str")
        return _island_call_node(
            tget(tacc(receiver, "type"), "name", "island"),
            "__str__",
            [receiver],
            str_type,
            "ps_island_call",
            span,
            {"island": {"name": "__str__", "want": str_type}, "island_npos": 0, "island_nkw": 0},
        )

    def _island_unmarshal(
        self, obj: dict[str, Any], expect: dict[str, Any], span: dict[str, Any], node: ast.AST
    ) -> dict[str, Any]:
        """Unmarshal an island handle into a typed local value."""
        self._island_validate_expect(node, expect)
        return _island_call_node(
            "island",
            "unmarshal",
            [obj],
            expect,
            "ps_island_unmarshal",
            span,
            {"island": {"name": "unmarshal", "want": expect}},
        )

    def _island_getattr(
        self, obj: dict[str, Any], name: str, span: dict[str, Any], node: ast.AST, expect: dict[str, Any] | None
    ) -> dict[str, Any]:
        """`response.status_code`: one attribute out of an island handle.

        The value's type has to come from the destination annotation: the
        island returns a boxed value and the trampoline needs to know which
        scalar to ask for (`island_getattr(handle, name, want)`).
        """
        if expect is None or tget(expect, "island"):
            # No annotation: the attribute stays an island handle, which is
            # what chaining needs - `arr.shape` is a tuple no scalar want can
            # unmarshal, but as a handle it subscripts, compares and passes
            # back into the island like any other object.
            handle_t = _island_handle(f"{tget(tacc(obj, 'type'), 'name') or 'island'}.{name}")
            expr = self._abi_call(
                tget(tacc(obj, "type"), "name") or "island", name, [obj], handle_t, "ps_island_getattr", span
            )
            tset(expr, "island", {"name": name, "want": handle_t})
            return expr
        self._island_validate_expect(node, expect)
        expr = self._abi_call(tget(tacc(obj, "type"), "name", "island"), name, [obj], expect, "ps_island_getattr", span)
        tset(expr, "island", {"name": name, "want": expect})
        return expr

    def _island_getitem(
        self,
        node: ast.Subscript,
        obj: dict[str, Any],
        index: dict[str, Any],
        span: dict[str, Any],
        expect: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """`pair["x"]`: one subscript out of an island handle (issue #612).

        The island side has real dict semantics, so the key crosses as a
        string and the value unboxes through the `want` mechanism, exactly
        like `_island_getattr`; the want type comes from the destination
        annotation via `_expr`'s `expect` plumbed into `_subscript`.
        """
        key = tacc(index, "value") if tacc(index, "kind") == "const" else None
        if tacc(tacc(index, "type"), "kind") != "str" or key is None:
            # numpy indexing is the shape that matters: integer keys, bool
            # masks (themselves island arrays) and computed keys all ride
            # operator.getitem, which reproduces PyObject_GetItem exactly.
            self._island_check_arg(node, index)
            return self._island_operator_invoke(node, "getitem", [obj, index], span, expect)
        if expect is None or tget(expect, "island"):
            self.fail(
                node,
                "PS1001",
                "an island subscript needs an annotation (int, float, bool, str, bytes or list[...]) before use",
            )
        self._island_validate_expect(node, expect)
        return _island_call_node(
            "island",
            "getitem",
            [obj, _const_str_node(key, span)],
            expect,
            "ps_island_getitem",
            span,
            {"island": {"key": key, "want": expect}},
        )

    # boxed:end

    def _resolve_module(self, node: ast.Attribute) -> tuple[str, str, str, str] | None:
        """Dotted spelling, module, member, and status for an import chain.

        Status is `lowered`, `queued`, `missing`, or `value` when the chain
        names the module object itself.
        """

        attrs: list[str] = []
        cur: ast.AST = node
        while isinstance(cur, ast.Attribute):
            attrs.append(cur.attr)
            cur = cur.value
        if not isinstance(cur, ast.Name):
            return None
        binding = self.bindings.get(cur.id)
        if binding is None:
            return None
        attrs.reverse()
        dotted = ".".join([cur.id, *attrs])
        if binding.kind == "func" and alias_name(binding.module, binding.attr) is not None:
            if not attrs:
                return None
            member = ".".join([binding.attr, *attrs])
            status = "lowered" if member_callable(binding.module, member) else "missing"
            return self._finish_resolve(dotted, binding.module, member, status)
        if binding.kind == "erased":
            member = ".".join(attrs)
            return dotted, binding.module, member, "erased"
        if binding.kind == "pkg":
            module = binding.module
            for attr in attrs[:-1]:
                child = f"{module}.{attr}"
                if self._export_lookup(child, None) is None:
                    return dotted, module, ".".join(attrs), "missing"
                module = child
            if not attrs:
                return dotted, module, "", "value"
            return dotted, module, attrs[-1], "pkg"
        # boxed:begin
        if binding.kind == "island":
            if not attrs:
                return dotted, binding.module, "", "value"
            if binding.rooted:
                prefix = binding.module.split(".")[1:]
                if attrs[: len(prefix)] == prefix:
                    rest = attrs[len(prefix) :]
                    if not rest:
                        return dotted, binding.module, "", "value"
                    member = rest[-1]
                    extra = rest[:-1]
                    module = binding.module if not extra else binding.module + "." + ".".join(extra)
                    return dotted, module, member, "island"
            member = attrs[-1]
            extra = attrs[:-1]
            module = binding.module if not extra else binding.module + "." + ".".join(extra)
            return dotted, module, member, "island"
        if binding.kind == "island_member":
            if not attrs:
                return dotted, binding.module, binding.attr, "island"
            member = attrs[-1]
            extra = attrs[:-1]
            base = f"{binding.module}.{binding.attr}" if binding.attr else binding.module
            module = base if not extra else base + "." + ".".join(extra)
            return dotted, module, member, "island"
        # boxed:end
        if binding.kind != "module":
            return None
        if binding.module == "collections" and len(attrs) > 1 and attrs[0] == "abc":
            # Issue #412: `collections.abc.Sequence` through `import
            # collections.abc` (or `import collections`) is the erased
            # annotation-only module, the same as the `typing` spelling.
            return dotted, "collections.abc", ".".join(attrs[1:]), "erased"
        if binding.rooted:
            prefix = binding.module.split(".")[1:]
            if attrs[: len(prefix)] != prefix:
                head = binding.module.split(".")[0]
                module = ".".join([head, *attrs[:-1]]) if len(attrs) > 1 else head
                member = attrs[-1] if attrs else ""
                if not member:
                    return dotted, module, "", "value"
                return self._finish_resolve(dotted, module, member, self._use_status(module))
            rest = attrs[len(prefix) :]
            if not rest:
                return dotted, binding.module, "", "value"
            member = rest[-1]
            extra = rest[:-1]
            module = binding.module if not extra else binding.module + "." + ".".join(extra)
            return self._finish_resolve(dotted, module, member, self._use_status(module))
        if not attrs:
            return dotted, binding.module, "", "value"
        member = attrs[-1]
        extra = attrs[:-1]
        module = binding.module if not extra else binding.module + "." + ".".join(extra)
        return self._finish_resolve(dotted, module, member, self._use_status(module))

    def _queued(self, node: ast.AST, dotted: str) -> NoReturn:
        self.fail(node, "PS2101", f"{dotted} is queued in the stdlib subset and is not lowered yet")

    def _is_environ(self, node: ast.AST) -> bool:
        """True when `node` spells `os.environ` through a module import chain.

        `os.environ` is not a materialized value: it lowers at each use site
        (subscript, `in`, `.get`) to a dedicated env call, so the receiver
        spelling is checked before the generic attribute path fences it.
        """
        if not isinstance(node, ast.Attribute):
            return False
        resolved = self._resolve_module(node)
        return resolved is not None and resolved[1] == "os" and resolved[2] == "environ" and resolved[3] == "lowered"

    def _is_mod(self, node: ast.expr, module: str, name: str) -> bool:
        if not isinstance(node, ast.Call) or node.keywords:
            return False
        func = node.func
        if isinstance(func, ast.Name):
            binding = self.bindings.get(func.id)
            return (
                binding is not None
                and binding.kind == "func"
                and binding.module == module
                and binding.attr == name
                and not binding.queued
            )
        if isinstance(func, ast.Attribute):
            resolved = self._resolve_module(func)
            return resolved is not None and resolved[1] == module and resolved[2] == name and resolved[3] == "lowered"
        return False

    def _named_temp_call(self, node: ast.expr) -> bool:
        """Same resolution as `_is_mod` for tempfile.NamedTemporaryFile, but
        keeps the `mode`/`delete` keywords (the call itself rejects any
        other keyword).
        """
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        if isinstance(func, ast.Name):
            binding = self.bindings.get(func.id)
            return (
                binding is not None
                and binding.kind == "func"
                and binding.module == "tempfile"
                and binding.attr == "NamedTemporaryFile"
                and not binding.queued
            )
        if isinstance(func, ast.Attribute):
            resolved = self._resolve_module(func)
            return (
                resolved is not None
                and resolved[1] == "tempfile"
                and resolved[2] == "NamedTemporaryFile"
                and resolved[3] == "lowered"
            )
        return False

    def _pending_module_class_leaf(self, typ: dict[str, Any]) -> bool:
        """A class leaf of `typ` the collect pass has not registered yet (issue #1670).

        The binding scan runs before the class collection, so a leaf naming
        one of the module's own classes is visible in the class nodes but
        absent from the class table. Imported classes register at the import
        binding, so they never count as pending.
        """
        pending = {node.name for node in getattr(self, "module_class_nodes", [])}
        if not pending:
            return False
        seen: list[dict[str, Any]] = [typ]
        while seen:
            cur = seen.pop()
            if tget(cur, "kind") == "class":
                name = str(tget(cur, "name") or "")
                if name in pending and name not in self.classes:
                    return True
            for key in ("elem", "key", "value"):
                inner = cur.get(key)
                if isinstance(inner, dict):
                    seen.append(inner)
            for inner in tget(cur, "arms") or []:
                if isinstance(inner, dict):
                    seen.append(inner)
        return False

    def _call_refs_pending_module_class(self, expr: ast.AST) -> bool:
        """A bare Name anywhere in the expression spelling one of the module's
        own classes the collect pass has not registered yet (issue #1670, the
        explicit parse spelling's mirror): the scan runs before the
        class collection, so resolving the reference now would answer the
        wrong-layer lie that the class is not lowered."""
        pending = {node.name for node in getattr(self, "module_class_nodes", [])}
        if not pending:
            return False
        for node in ast.walk(expr):
            if isinstance(node, ast.Name) and node.id in pending and node.id not in self.classes:
                return True
        return False

    def _module_class_name(self, name: str) -> str | None:
        """The class `name` names at module scope, or None.

        The class table is not filled yet when a module assignment binds
        (the collect pass runs after the split), so the module's own class
        nodes are the source here. An imported class is in the table
        already.
        """
        for node in getattr(self, "module_class_nodes", []):
            if node.name == name:
                return node.name
        aliased = self.class_aliases.get(name, name)
        if aliased in self.classes:
            return aliased
        return None

    def _implicit_type_alias_shape(self, node: ast.expr) -> bool:
        """True when a bare module assign's value spells a type, not a value.

        The shapes: `Union[...]` / `Optional[...]` subscripts through the
        typing spellings, and the `A | B` arms where every leaf is one of
        the module's own classes, a builtin type, or an alias already
        bound. Anything else keeps the ordinary value path — a subscripted
        value read (`x = xs[0]`) never resolves through a typing alias
        head, so the two namespaces do not blur.
        """
        if isinstance(node, ast.Subscript):
            return self._typing_alias(node.value) in {"Union", "Optional"}
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            leaves = self._union_arms(node)
            return bool(leaves) and all(self._type_leaf_shape(leaf) for leaf in leaves)
        return False

    def _type_leaf_shape(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            if self._module_class_name(node.id) is not None:
                return True
            if node.id in {"int", "float", "bool", "str", "bytes"}:
                return True
            if node.id in self.type_alias_types:
                return True
            return self._typing_alias(node) is not None
        if isinstance(node, ast.Attribute):
            return self._resolve_module(node) is not None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return all(self._type_leaf_shape(leaf) for leaf in self._union_arms(node))
        return False

    def _optimistic_module_annotation(self, node: ast.expr) -> dict[str, Any] | None:
        """The pass-ordering-tolerant annotation resolution (issues #1670, #1754).

        The module binding scan runs before the class collection, so a user
        class name cannot resolve through the ordinary annotation path. When
        every user-type leaf of the annotation is one of the module's own
        classes, the type composes optimistically: the honest verdict for the
        binding then comes from the value, not the scan order. None when any
        leaf does not resolve, so the caller re-raises the original fence.
        """
        if isinstance(node, ast.Name):
            cls = self._module_class_name(node.id)
            if cls is not None:
                return _type_rt({"kind": "class", "name": cls})
            if node.id in {"int", "float", "bool", "str", "bytes"}:
                return _type_rt({"kind": node.id})
            return None
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "list":
            elem = self._optimistic_module_annotation(node.slice)
            if elem is None:
                return None
            return _type_rt({"kind": "list", "elem": elem})
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "dict"
            and isinstance(node.slice, ast.Tuple)
            and len(node.slice.elts) == 2
        ):
            key = self._optimistic_module_annotation(node.slice.elts[0])
            value = self._optimistic_module_annotation(node.slice.elts[1])
            if key is None or value is None:
                return None
            return _type_rt({"kind": "dict", "key": key, "value": value})
        return None

    def _bind_module_assign(self, stmt: ast.stmt) -> None:
        try:
            # D4a (issue #439): `C.a = v` writes the class attribute. The
            # compiled subset keeps class state on instances only, so the
            # class-level write has no lowering and fences with its own
            # message instead of the generic module-assignment one.
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                target = stmt.target if isinstance(stmt, ast.AnnAssign) else stmt.targets[0]
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                    cls = self._module_class_name(target.value.id)
                    if cls is not None:
                        self.fail(
                            stmt,
                            "PS2002",
                            f"{cls}.{target.attr} writes a class attribute: the subset keeps "
                            "class state on instances (an instance field or a property setter)",
                        )
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                if stmt.value is None:
                    self._annotation(stmt.annotation)  # a bare declaration binds nothing
                    return
                if self._is_type_alias_stmt(stmt):
                    self._declare_type_alias(stmt.target.id, stmt.value, stmt)
                    return
                try:
                    typ = self._annotation(stmt.annotation)
                except Fence:
                    # The binding scan runs before the class collection, so
                    # an annotation naming one of the module's own classes
                    # would fence PS1106 for pass ordering alone (issue
                    # #1670). Resolve it optimistically instead: the binding
                    # logic then answers the honest verdict for the value
                    # (a constructor call is no module constant) instead of
                    # the wrong-layer lie that the class is not lowered.
                    # The container spellings compose the same way (issue
                    # #1754): `list[H]` is the class element inside the
                    # ordinary list shape.
                    typ = self._optimistic_module_annotation(stmt.annotation)
                    if typ is None:
                        raise
                accumulated = self._infer_accumulated_type(stmt)
                if accumulated is not None:
                    # Issue #2467 at module scope: a partially bare nested
                    # annotation pins from the writes the module's functions
                    # make, the same scan the function-local binding gets.
                    typ = accumulated
                is_call = isinstance(stmt.value, ast.Call)
                shape = stmt.value.func if is_call else None
                is_pattern_call = (
                    is_call
                    and isinstance(shape, ast.Attribute)
                    and shape.attr == "compile"
                    and isinstance(shape.value, ast.Name)
                    and shape.value.id == "re"
                    and len(stmt.value.args) in {1, 2}
                    and not stmt.value.keywords
                    and all(isinstance(a, ast.Constant) for a in stmt.value.args[1:])
                )
                hoists = (self._script_line is None or stmt.lineno < self._script_line) and id(
                    stmt
                ) not in self._guard_stmts
                if (
                    tacc(typ, "kind") == "func"
                    or (
                        isinstance(stmt.value, ast.Call)
                        and hoists
                        and not is_pattern_call
                        # A call result takes a module slot only when a
                        # definition body reads the name (the #502 case).
                        # The scan marked that slot; an entry-only call
                        # assign keeps master's path: it lowers inside the
                        # entry with its readers in source order (E1).
                        and tget(self.global_slots.get(stmt.target.id, {}), "call")
                        and not tget(self.global_slots.get(stmt.target.id, {}), "entry_init")
                    )
                ) and not self._deferring:
                    # A Callable-annotated module name may bind a function
                    # value, and a call result takes a global slot (#502):
                    # signatures do not exist yet, so binding waits for the
                    # deferred pass after sigs. A scriptish module leaves it:
                    # the assignment lowers inside the entry.
                    self.deferred_module.append(stmt)
                    return
                if isinstance(stmt.value, ast.Set):
                    folded = self._module_set_literal(stmt.value)
                    if folded is not None:
                        self._expect(stmt, tacc(folded, "type"), typ, stmt.target.id)
                        self._store_constant(stmt.target.id, folded, stmt)
                        return
                if isinstance(stmt.value, ast.Name) and (const := self._module_const_container(stmt.value)) is not None:
                    name, typ2 = const
                    self.fail(
                        stmt,
                        "PS2002",
                        f"{stmt.target.id} = {name} copies the module-scope constant {name}: a copy-on-alias "
                        f"is not representable — {_one_identity_note(name, typ2)}",
                    )
                if isinstance(stmt.value, ast.Call) and self._pending_module_class_leaf(typ):
                    # Issue #1670: the value lowers against a class the
                    # collect pass has not registered yet, so the lowering —
                    # the typed-parse gate is the case that reports it —
                    # would answer the wrong-layer lie that the class is not
                    # lowered. The binding can never be a module constant
                    # either way (a call's result is runtime work), so the
                    # constant fence is the honest verdict here exactly the
                    # way it is for the constructor spelling; a scriptish
                    # module retracts it and the statement relowers inside
                    # the entry, where the class table is whole.
                    self.fail(stmt, "PS2002", "a module assignment must be a constant")
                if isinstance(stmt.value, ast.Tuple) and _type_kind(typ) == "list":
                    # A tuple literal under a variadic-tuple annotation is
                    # the homogeneous list the annotation spells: the fold
                    # would freeze it as the fixed-width record the elements
                    # happen to make, so the expression lowering - the one
                    # the expect context coerces - takes it instead (#2007's
                    # module-scope half).
                    value = None
                else:
                    value = self._module_fold(stmt.value)
                if value is None:
                    # An optional target keeps its raw constant: each read
                    # boxes it into the tagged cell.
                    value = self._expr(stmt.value, None if tget(typ, "optional") else typ)
                prelude_temps = {
                    str(tget(prelude_stmt, "target"))
                    for prelude_stmt in self.prelude
                    if tget(prelude_stmt, "kind") == "assign"
                }
                uses_prelude_temp = bool(prelude_temps) and _uses_temp_names(value, prelude_temps)
                if (tacc(typ, "kind") == "class" and tget(typ, "name") in PTR_CLASSES) or (
                    (
                        module_needs_slot(value)
                        or uses_prelude_temp
                        or isinstance(stmt.value, (ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp))
                    )
                    and (_module_closed(value) or self.prelude)
                ):
                    # A runtime-pointer record (threading, queue), a container
                    # (list, dict) or a value constructed through compiler
                    # temporaries must keep one runtime home: the temps have
                    # no module scope to dangle from, and a stored constant
                    # would re-emit the construction at every read. The slot
                    # keeps one pointer for the process (#512).
                    self._bind_threading_global(stmt.target.id, value, typ, stmt)
                    return
                if not _module_closed(value):
                    self.fail(stmt, "PS2002", "a module assignment must be a constant")
                if tget(typ, "optional") and not (
                    tacc(tacc(value, "type"), "kind") == "none" or types_equal(tacc(value, "type"), tacc(typ, "elem"))
                ):
                    self.fail(
                        stmt,
                        "PS1003",
                        f"{stmt.target.id} is {_show(tacc(value, 'type'))}, annotation says {_show(typ)}",
                    )
                elif not tget(typ, "optional"):
                    self._expect(stmt, tacc(value, "type"), typ, stmt.target.id)
                if stmt.target.id in self.global_slots and not tget(self.global_slots[stmt.target.id], "call"):
                    # `count: int = 0` under a `global count` declaration is
                    # the same binding the bare assign serves: the slot
                    # activates and the constant emits as a ps_global_set_*
                    # initializer, or every mutation the function writes
                    # would land in a slot no read ever consults - the
                    # constant replay inlines the initializer's value.
                    target_name = stmt.target.id
                    if self._script_line is not None and stmt.lineno > self._script_line:
                        self.fail(stmt, "PS2002", "a module global initializer must precede script statements")
                    if tacc(value, "kind") != "const" or tget(tacc(value, "type"), "kind") not in {
                        "str",
                        "int",
                        "float",
                        "bool",
                        "bytes",
                    }:
                        self.fail(
                            stmt,
                            "PS2002",
                            "a module global initializer must be a str, int, float, bool or bytes constant",
                        )
                    slot = self.global_slots[target_name]
                    if tget(slot, "type") is None:
                        tset(slot, "type", tacc(value, "type"))
                    elif not types_equal(tacc(slot, "type"), tacc(value, "type")):
                        self.fail(stmt, "PS2002", f"global {target_name} is already bound")
                    if not tget(slot, "active"):
                        self._activate_slot(target_name, stmt)
                    init = self._global_set(target_name, value, span_of(stmt, self.filename))
                    self.global_inits.append(tacc(init, "expr"))
                    return
                self._store_constant(stmt.target.id, value, stmt)
                return
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target = stmt.targets[0].id
                if self._implicit_type_alias_shape(stmt.value):
                    # PEP 613's implicit alias: `Pet = Union[Cat, Dog]` and
                    # `Pet = Cat | Dog` bind in the annotation namespace
                    # exactly like the explicit `: TypeAlias` spelling. The
                    # value is never a runtime object in the subset, so the
                    # alias is the only honest reading.
                    self._declare_type_alias(target, stmt.value, stmt)
                    return
                nt_call = self._namedtuple_call(stmt.value)
                if nt_call is not None:
                    self._namedtuple_decl(target, nt_call, stmt)
                    return
                tv_call = self._typevar_call(stmt.value)
                if tv_call is not None:
                    self._declare_typevar(target, tv_call, stmt)
                    return
                newtype_call = self._newtype_call(stmt.value)
                if newtype_call is not None:
                    self._declare_newtype(target, newtype_call, stmt)
                    return
                if isinstance(stmt.value, ast.Name) and (const := self._module_const_container(stmt.value)) is not None:
                    # `ys = xs` freezes a copy of the constant's literal at
                    # bind time: CPython would alias the one container, and a
                    # copy-on-alias is not representable (issue #525). In a
                    # script the fence retracts and the statement re-fences
                    # from the entry; in a definition-only module it stays.
                    name, typ = const
                    self.fail(
                        stmt,
                        "PS2002",
                        f"{target} = {name} copies the module-scope constant {name}: a copy-on-alias "
                        f"is not representable — {_one_identity_note(name, typ)}",
                    )
                if isinstance(stmt.value, (ast.List, ast.Dict, ast.Set)) and not self._deferring:
                    # An unannotated empty container display types from the
                    # item writes the module's functions make - the same
                    # accumulated scan a function-local display gets. A
                    # proven type routes the binding through the slot path
                    # exactly like the annotated spelling: the container
                    # keeps one identity for the process instead of fencing
                    # every function reader with the script-body verdict.
                    from pyscriptc.lower._stmt_a import _empty_container_expr

                    if _empty_container_expr(stmt.value):
                        accumulated = self._infer_accumulated_type(stmt)
                        if accumulated is not None:
                            value = self._expr(stmt.value, accumulated)
                            if module_needs_slot(value) and (_module_closed(value) or self.prelude):
                                self._bind_threading_global(target, value, accumulated, stmt)
                                return
                shape2 = stmt.value.func if isinstance(stmt.value, ast.Call) else None
                is_pattern_call2 = (
                    shape2 is not None
                    and isinstance(shape2, ast.Attribute)
                    and shape2.attr == "compile"
                    and isinstance(shape2.value, ast.Name)
                    and shape2.value.id == "re"
                    and len(stmt.value.args) in {1, 2}
                    and not stmt.value.keywords
                    and all(isinstance(a, ast.Constant) for a in stmt.value.args[1:])
                )
                hoists = (self._script_line is None or stmt.lineno < self._script_line) and id(
                    stmt
                ) not in self._guard_stmts
                is_call = isinstance(stmt.value, ast.Call)
                # A call result takes a module slot when a definition body
                # reads the name (the #502 case). The scan marked that slot;
                # an entry-only call assign keeps master's path: it lowers
                # inside the entry with its readers in source order (E1).
                call_slot = (
                    is_call
                    and tget(self.global_slots.get(target, {}), "call")
                    and not tget(self.global_slots.get(target, {}), "entry_init")
                )
                if (
                    not self._deferring
                    and not is_pattern_call2
                    # Under the fallback tier the island seed owns a call
                    # assign: deferring it would lower the call native-side
                    # and marshal its arguments (`pickle.dumps(square)`
                    # fences on the func the seed runs fine). The ordinary
                    # path below keeps the fence set the island plan reads.
                    and not (self.fallback_definitions and is_call)
                    # The call-assign case widens the rule to a scriptish
                    # module: the assign may precede the first script
                    # statement and still take a slot. Every other value
                    # keeps master's rule (a definition-only module), so
                    # a script's other assigns lower inside the entry.
                    and (call_slot if is_call else self._script_line is None)
                    and isinstance(
                        stmt.value,
                        (ast.Name, ast.Lambda, ast.Call, ast.Attribute, ast.Subscript, ast.IfExp),
                    )
                ):
                    # `h = f` / `p = functools.partial(...)` may hold a
                    # callable: signatures do not exist yet, so binding waits
                    # for the deferred pass after sigs. A call result takes a
                    # global slot (#502) and must precede the first script
                    # statement to hoist; anything else keeps the scriptish
                    # rule: the assignment lowers inside the entry.
                    self.deferred_module.append(stmt)
                    return
                if target in self.global_slots and _is_none_expr(stmt.value):
                    self._activate_slot(target, stmt)
                    return
                if target in self.global_slots and not tget(self.global_slots[target], "call"):
                    # `count = 0` under a `global count` declaration: the slot
                    # activates and the constant is emitted as a ps_global_set_*
                    # initializer at the top of main. In a script, only an
                    # initializer before the first entry statement may hoist;
                    # later ones keep source order inside the entry instead.
                    if self._script_line is not None and stmt.lineno > self._script_line:
                        self.fail(stmt, "PS2002", "a module global initializer must precede script statements")
                    value = self._module_fold(stmt.value)
                    if value is None:
                        value = self._expr(stmt.value)
                    if (
                        tacc(value, "kind") != "const"
                        or tacc(tacc(value, "type"), "kind") not in {"int", "str", "float", "bool", "bytes"}
                        or not _module_closed(value)
                    ):
                        self.fail(
                            stmt,
                            "PS2002",
                            "a module global initializer must be a str, int, float, bool or bytes constant",
                        )
                    slot = self.global_slots[target]
                    if tget(slot, "type") is None:
                        tset(slot, "type", tacc(value, "type"))
                    elif not types_equal(tacc(slot, "type"), tacc(value, "type")):
                        self.fail(stmt, "PS2002", f"global {target} is already bound")
                    if not tget(slot, "active"):
                        self._activate_slot(target, stmt)
                    init = self._global_set(target, value, span_of(stmt, self.filename))
                    self.global_inits.append(tacc(init, "expr"))
                    return
                if isinstance(stmt.value, ast.Tuple):
                    self._store_tuple_constant(target, stmt.value, stmt)
                    return
                if isinstance(stmt.value, ast.Set):
                    folded = self._module_set_literal(stmt.value)
                    if folded is not None:
                        self._store_constant(target, folded, stmt)
                        return
                value = self._module_fold(stmt.value)
                if value is None:
                    folded_path = self._module_path_constant(stmt.value)
                    if folded_path is not None:
                        value, frozen, is_path = folded_path
                        self._store_constant(target, value, stmt)
                        if is_path:
                            tset(self._module_frozen_paths, target, frozen)
                        return
                if (
                    value is None
                    and isinstance(stmt.value, ast.Call)
                    and self._call_refs_pending_module_class(stmt.value)
                ):
                    # Issue #1670's mirror for the explicit spellings: a call
                    # result is never a module constant, so the constant fence
                    # is the honest verdict; lowering it now would resolve the
                    # class reference against the not-yet-collected table.
                    self.fail(stmt, "PS2002", "a module assignment must be a constant")
                if value is None:
                    value = self._expr(stmt.value)
                # boxed:begin
                if tget(tacc(value, "type"), "island") and self.fallback_definitions:
                    # An island value at module scope (issue #webfw): the seed
                    # already built the object (an app, a client, a parser);
                    # re-running the call native would create a second
                    # instance and the two halves of the program would see
                    # different objects. The slot reads the island's own
                    # object through the def-handle trampoline.
                    self._bind_island_global(target, value, stmt)
                    return
                # boxed:end
                if (
                    module_needs_slot(value)
                    or isinstance(stmt.value, (ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp))
                ) and self._script_line is None:
                    # A definition-only module binds a container or parser the
                    # threading way: the slot keeps one pointer for the
                    # process (#512). A script leaves it: the assignment
                    # lowers inside the entry, a real store per run.
                    self._bind_threading_global(target, value, tacc(value, "type"), stmt)
                    return
                # re.compile of one str constant is the Pattern call a function
                # already lowers. Store that call and re-emit it at each read.
                # It is not a const kind and not a runtime global. Flags, extra
                # arguments, and a non-constant pattern stay fenced here.
                if (
                    tacc(value, "kind") not in {"const", "list", "dict", "tuple-const"} or not _module_closed(value)
                ) and not self._one_str_pattern(stmt.value, value):
                    self.fail(stmt, "PS2002", "a module assignment must be a constant")
                self._store_constant(target, value, stmt)
                return
            if isinstance(stmt, ast.Assign) and len(stmt.targets) > 1:
                names = [target.id for target in stmt.targets if isinstance(target, ast.Name)]
                if len(names) == len(stmt.targets):
                    if (
                        isinstance(stmt.value, ast.Name)
                        and (const := self._module_const_container(stmt.value)) is not None
                    ):
                        name, typ = const
                        self.fail(
                            stmt,
                            "PS2002",
                            f"{names[0]} = {name} copies the module-scope constant {name}: a copy-on-alias "
                            f"is not representable — {_one_identity_note(name, typ)}",
                        )
                    value = self._module_fold(stmt.value)
                    if value is None:
                        value = self._expr(stmt.value)
                    if tacc(value, "kind") not in {"const", "list", "dict", "tuple-const"}:
                        self.fail(stmt, "PS2002", "a module assignment must be a constant")
                    for name in names:
                        self._store_constant(name, value, stmt)
                    return
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], (ast.Tuple, ast.List))
                and isinstance(stmt.value, ast.Tuple)
            ):
                elts = stmt.targets[0].elts
                names = [elt.id for elt in elts if isinstance(elt, ast.Name)]
                if len(stmt.value.elts) == len(elts) and len(names) == len(elts):
                    for name, part in zip(names, stmt.value.elts, strict=True):
                        if isinstance(part, ast.Name) and (const := self._module_const_container(part)) is not None:
                            cname, ctyp = const
                            self.fail(
                                stmt,
                                "PS2002",
                                f"{name} = {cname} copies the module-scope constant {cname}: a copy-on-alias "
                                f"is not representable — {_one_identity_note(cname, ctyp)}",
                            )
                        value = self._module_fold(part)
                        if value is None:
                            value = self._expr(part)
                        if tacc(value, "kind") != "const":
                            self.fail(stmt, "PS2002", "a module assignment must be a constant")
                        self._store_constant(name, value, stmt)
                    return
            self.fail(stmt, "PS2002", "module assignment is not lowered")
        except Fence as exc:
            self.caught.append(exc)

    def _module_path_text(self, node: ast.expr, depth: int = 0) -> str | None:
        """The frozen text of a closed module-scope path expression, or None.

        `Path(__file__).resolve().parent` and the joins below it are pure
        string work over values fixed at compile time, so the expression
        folds here the way the scalar constants do. `__file__` is already
        the source's absolute path frozen at compile time, so resolving
        under it stays inside the compile-time semantics. A constant defined
        later in source order resolves transitively through the module's
        assignment expressions; the depth guard keeps a cycle from
        recursing forever. Anything outside the closed shape (runtime
        values, methods with arguments, os.path calls) returns None and the
        ordinary path decides.
        """
        import os
        from pathlib import PurePosixPath

        if depth > 8:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            if node.id == "__file__":
                return os.path.abspath(self.filename)
            frozen = self._module_frozen_paths.get(node.id)
            if frozen is not None:
                return frozen
            expr = self._module_assign_exprs.get(node.id)
            if expr is not None and expr is not node:
                return self._module_path_text(expr, depth + 1)
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left = self._module_path_text(node.left, depth)
            right = self._module_path_text(node.right, depth)
            if left is None or right is None:
                return None
            return str(PurePosixPath(left) / right)
        if isinstance(node, ast.Attribute):
            base = self._module_path_text(node.value, depth)
            if base is None:
                return None
            path = PurePosixPath(base)
            if node.attr == "parent":
                return str(path.parent)
            if node.attr in {"name", "stem", "suffix"}:
                return str(getattr(path, node.attr))
            return None
        if isinstance(node, ast.Call) and not node.keywords:
            func = node.func
            if isinstance(func, ast.Name) and func.id in {"Path", "PosixPath", "PurePath", "PurePosixPath"}:
                if len(node.args) == 1:
                    return self._module_path_text(node.args[0], depth)
                return None
            if isinstance(func, ast.Attribute):
                base = self._module_path_text(func.value, depth)
                if base is None or node.args:
                    return None
                if func.attr == "resolve":
                    return os.path.realpath(base)
                if func.attr == "as_posix":
                    return str(PurePosixPath(base))
            return None
        return None

    def _module_path_constant(self, node: ast.expr) -> tuple[dict[str, Any], str, bool] | None:
        """The stored constant for a closed path expression, or None.

        The expression folds to its frozen text and stores the way the
        direct constructor `Path("...")` already does: the lowering of that
        constructor call, re-emitted at each read. The text rides on the
        record so a later constant (`DATA = ROOT / "data"`) folds through
        it. A pure string result (`ROOT.name`) stores as a plain str
        constant instead.
        """
        from pathlib import PurePosixPath

        is_str_result = (isinstance(node, ast.Attribute) and node.attr in {"name", "stem", "suffix"}) or (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "as_posix"
        )
        frozen = self._module_path_text(node)
        if frozen is None:
            return None
        span = span_of(node, self.filename)
        frozen = str(PurePosixPath(frozen))
        # The native-plane data rebase (issue #1635): a frozen text under the
        # program root does not bake as a bare constant when the compile
        # stages sibling data. The root string rides a `ps_data_rebase` call
        # instead, so a relocated binary resolves the lookup against the
        # staged `pyscriptc-data` tree, falling back to the compile-time path
        # when the staged tree is absent. Texts outside the root stay bare
        # constants: the runtime prefix rule would pass them through
        # unchanged, so the call would be dead weight.
        root = self.data_rebase_root
        rebase = bool(root) and (frozen == root or frozen.startswith(root + "/"))
        if is_str_result:
            if rebase:
                return (
                    self._abi_call(
                        "pyscriptc.data",
                        "rebase",
                        [
                            _const_str(frozen, span),
                            _const_str(root, span),
                            _const_str(self.data_rebase_name, span),
                        ],
                        {"kind": "str"},
                        "ps_data_rebase",
                        span,
                    ),
                    frozen,
                    False,
                )
            return _const_str(frozen, span), frozen, False
        ctor = ast.Call(
            func=ast.Name(id="Path", ctx=ast.Load()),
            args=[ast.Constant(value=frozen)],
            keywords=[],
        )
        ast.copy_location(ctor, node)
        try:
            value = self._expr(ctor)
        except Fence:
            return None
        if value is None or isinstance(value, (str, int, bool, list)):
            return None
        if rebase and tget(value, "kind") == "call" and isinstance(tget(value, "args"), list) and tacc(value, "args"):
            tacc(value, "args")[0] = self._abi_call(
                "pyscriptc.data",
                "rebase",
                [
                    _const_str(frozen, span),
                    _const_str(root, span),
                    _const_str(self.data_rebase_name, span),
                ],
                {"kind": "str"},
                "ps_data_rebase",
                span,
            )
        return value, frozen, True

    def _module_scope_scalar(self, node: ast.expr) -> Any:
        """The scalar a module-scope Name or Attribute resolves to, or MISSING.

        The compile-time evaluator's scope callback (issue #1773): the
        operand positions of a constant expression read the same constants
        the assignment position reads — through the module fold's own
        resolution, so there is exactly one scope implementation. Container
        constants are not scalars: they answer MISSING and the expression
        keeps the ordinary path.
        """

        folded = self._module_fold(node)
        if folded is None:
            return MISSING
        value = _raw_const(folded)
        if value is _MISSING:
            return MISSING
        return value

    def _module_fold(self, node: ast.expr) -> dict[str, Any] | None:
        """Fold a module-scope expression over constants into a typed constant value.

        Inside a function the operands lower through `if` prelude statements;
        module scope has no body to hold them, so the value folds here. A node
        that does not reduce to a closed constant returns None, and the
        ordinary path decides whether the assignment stores or fences.
        """
        if isinstance(node, ast.Constant):
            return _make_const(node.value, span_of(node, self.filename))
        if isinstance(node, ast.Name):
            overlay = getattr(self, "_fold_overlay", None)
            if overlay is not None and node.id in overlay:
                # A class body's own constants resolve ahead of the module
                # scope: the class namespace shadows it inside the body
                # (issue #1824).
                found = overlay[node.id]
                if tget(found, "kind") == "const":
                    return tmerge(found, {"span": span_of(node, self.filename)})
            shadow = getattr(self, "_fold_shadow", None)
            if shadow is not None and node.id in shadow:
                # A class-local the body bound as a runtime attribute has no
                # constant answer, and the module scope must not substitute
                # one of its own same-named constants: the fold refuses and
                # the value lowers against the slot instead.
                return None
            if node.id in self.constants:
                found = self.constants[node.id]
                span = span_of(node, self.filename)
                if tget(found, "kind") == "const":
                    return tmerge(found, {"span": span})
                if tget(found, "kind") == "tuple-const":
                    return found
            if node.id == "__name__":
                return _const_str(self.module_name or "__main__", span_of(node, self.filename))
            binding = self.bindings.get(node.id)
            if binding is not None and binding.kind == "const":
                constant = module_constant(binding.module, binding.attr)
                if constant is not None:
                    val, _ = constant
                    span = span_of(node, self.filename)
                    return _make_const(val, span)
            return None
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            binding = self.bindings.get(node.value.id)
            if binding is not None and binding.kind == "module":
                constant = module_constant(binding.module, node.attr)
                if constant is not None:
                    val, _ = constant
                    span = span_of(node, self.filename)
                    return _make_const(val, span)
            class_name = self.class_aliases.get(node.value.id, node.value.id)
            const = self._class_const(class_name, node.attr)
            if const is not None:
                return tmerge(const, {"span": span_of(node, self.filename)})
            return None
        if isinstance(node, ast.IfExp):
            truthy = _const_truthy(self._module_const(node.test))
            if truthy is None:
                return None
            return self._module_const(node.body if truthy else node.orelse)
        if isinstance(node, ast.BoolOp):
            values = [self._module_const(value) for value in node.values]
            result = values[-1]
            for value in values:
                truthy = _const_truthy(value)
                if truthy is None:
                    return None
                if truthy != isinstance(node.op, ast.And):
                    result = value
                    break
            return result
        if isinstance(node, (ast.UnaryOp, ast.BinOp, ast.Compare)):
            # The scalar algebra delegates to the shared compile-time
            # evaluator (issue #1773): operands resolve through the same
            # module constants the assignment position reads, and the
            # operator semantics — the i64 fidelity, the division-by-zero
            # refusals, the bool-bitwise spelling — are the evaluator's
            # own, shared with every other fold position in the compiler.
            value = evaluate_ast(node, resolve=self._module_scope_scalar)
            if value is MISSING:
                return None
            return _make_const(value, span_of(node, self.filename))
        if isinstance(node, ast.Tuple) and len(node.elts) >= 2:
            elems = [self._module_fold(elt) for elt in node.elts]
            if all(e is not None and tget(e, "kind") == "const" for e in elems):
                typ = self._tuple_type([tacc(elem, "type") for elem in elems], node)
                return {"kind": "tuple-const", "elems": elems, "type": typ, "span": span_of(node, self.filename)}
            return None
        if isinstance(node, ast.List) and node.elts and not any(isinstance(elt, ast.Starred) for elt in node.elts):
            elems = [self._module_fold(elt) for elt in node.elts]
            if all(e is not None and tget(e, "type") is not None for e in elems):
                elem_type = tacc(elems[0], "type")
                if all(types_equal(elem_type, tacc(elem, "type")) for elem in elems[1:]):
                    typ = {"kind": "list", "elem": elem_type}
                    return {
                        "kind": "list",
                        "elems": elems,
                        "type": typ,
                        "span": span_of(node, self.filename),
                    }
            return None
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            if node.value.id in self.constants:
                found = self.constants[node.value.id]
                if tget(found, "kind") == "tuple-const":
                    idx_val = _raw_const(self._module_fold(node.slice))
                    if isinstance(idx_val, int):
                        elems = tacc(found, "elems")
                        if -len(elems) <= idx_val < len(elems):
                            return elems[idx_val]
            return None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            return self._module_fold_call(node)
        return None

    def _module_fold_call(self, node: ast.Call) -> dict[str, Any] | None:
        # Execute a same-module pure function at compile time and splice its
        # answer: the mass-demotion fix of the ctfe program (issue #1818,
        # shaped in #1774). `TABLE = _build()` is how real packages spell
        # their tables, and the statement executor already runs loops,
        # mutation and recursion fuel-capped - the fold was never wired to
        # it. The wiring follows the decorator fold's own shape: the callee
        # and its same-module helpers lower in a probe module, the executor
        # runs the body over constant scalar arguments, and the materialized
        # answer splices wherever a hand-written literal would stand.
        #
        # The honesty rules, each verified before the answer splices:
        # the def must precede the assignment in the module body (CPython
        # binds the name at the def statement's own execution); arguments
        # fold to scalar constants; the execution must leave the compile-time
        # module object exactly as it found it (a global mutation is an
        # import-time effect a constant cannot carry); the answer must
        # materialize. Anything else returns None and the assignment keeps
        # its ordinary path.
        fn = self.module_fns.get(node.func.id) or self.scan_fn_defs.get(node.func.id)
        if fn is None or getattr(fn, "lineno", 0) >= getattr(node, "lineno", 0):
            return None
        if len(node.args) != len(fn.args.args):
            return None
        args: list[Any] = []
        for arg_node in node.args:
            value = evaluate_ast(arg_node, resolve=self._module_scope_scalar)
            if value is MISSING:
                return None
            if not (value is None or isinstance(value, (int, float, str, bytes, bool))):
                return None
            args.append(value)
        import copy as _copy

        from pyscriptc.ctfe import execute_function, materialize
        from pyscriptc.lower._decfold import _called_helpers

        helpers = _called_helpers(fn, {**self.scan_fn_defs, **self.module_fns})
        probe_body = [_copy.deepcopy(helper) for helper in helpers]
        if not any(helper.name == fn.name for helper in helpers):
            probe_body.append(_copy.deepcopy(fn))
        probe = ast.Module(body=probe_body, type_ignores=[])
        ast.fix_missing_locations(probe)
        try:
            probe_src = ast.unparse(probe)
        except Exception:
            return None
        try:
            # The probe carries the callee and its helpers only: lowering it
            # re-enters this same pass, but the probe's module scope holds no
            # assignments, so the recursion terminates in one level.
            from pyscriptc.lower import lower_source

            lowered = lower_source(probe_src, "<ctfe-module-fold>")
        except Exception:
            return None
        if tget(lowered, "fences"):
            return None
        fns = {
            tacc(f, "name"): ([tacc(p, "name") for p in tacc(f, "params")], tacc(f, "body"))
            for f in tacc(lowered, "functions")
        }
        if fn.name not in fns:
            return None
        globals_table: dict[str, Any] = {}
        for name, stored in self.constants.items():
            scalar = const_value(stored)
            if scalar is not MISSING:
                tset(globals_table, name, scalar)
        snapshot = _copy.deepcopy(globals_table)
        result = execute_function(fn.name, args, fns, globals_table)
        if result is MISSING:
            return None
        if globals_table != snapshot:
            return None
        out = materialize(result, span_of(node, self.filename))
        if out is MISSING:
            return None
        return out

    def _execute_module_statements(self, live: list[ast.stmt]) -> list[ast.stmt]:
        """Execute imperative module statements at compile time where the
        proof closes (the module-body slice of #1818): the loop-accumulation
        shape

            TABLE: list[int] = []
            for i in range(3):
                TABLE.append(i * 10)

        is how CPython builds the table at import. The scan cannot bind the
        for statement, so without the execution the assignment is exiled
        into the script entry where function bodies cannot read it. The
        pass-ordering answer: this pre-pass runs before the scriptish
        decision, executes the statement through the fuel-capped executor
        as a synthetic function whose locals seed from the module's own
        literal bindings, and writes the accumulated answer back into the
        binding's literal - `TABLE = []` becomes `TABLE = [0, 10, 20]` in
        the AST the scan then binds through master's own paths, slot
        identity and all. The statement itself leaves the module body: its
        effect is fully accounted.

        The honesty rules, each verified before anything rewrites: every
        name the statement reads is a literal-bound module name, a module
        function, or a builtin; exactly one module name is mutated or
        rebound and it is one of those literal bindings; the only store
        targets are that name and the loop variables; the probe lowers
        fence-free; the execution answers inside its budget; the answer
        round-trips through repr as a closed literal. Anything else keeps
        the statement on master's ordinary path.
        """
        state: dict[str, Any] = {}
        bindings: dict[str, ast.stmt] = {}
        fn_defs: dict[str, ast.FunctionDef] = {}
        out_stmts: list[ast.stmt] = []
        for stmt in live:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if isinstance(stmt, ast.FunctionDef):
                    fn_defs.setdefault(stmt.name, stmt)
                out_stmts.append(stmt)
                continue
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                target = targets[0] if len(targets) == 1 and isinstance(targets[0], ast.Name) else None
                value_node = stmt.value
                if target is not None and value_node is not None:
                    value = MISSING
                    try:
                        # Closed literals evaluate exactly - ast.literal_eval
                        # is the same proof the scan's own constant scan uses,
                        # and it covers the containers evaluate_ast declines.
                        literal_text = ast.unparse(value_node)
                        candidate = ast.literal_eval(literal_text)
                        if _literal_roundtrips(candidate):
                            value = candidate
                    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                        value = evaluate_ast(
                            value_node,
                            resolve=lambda n: state.get(n.id, MISSING) if isinstance(n, ast.Name) else MISSING,
                        )
                    if value is not MISSING and _literal_roundtrips(value):
                        state[target.id] = value
                        bindings[target.id] = stmt
                    else:
                        state.pop(target.id, None)
                        bindings.pop(target.id, None)
                out_stmts.append(stmt)
                continue
            if isinstance(stmt, (ast.For, ast.While, ast.If)):
                if self._execute_one_module_stmt(stmt, state, bindings, fn_defs):
                    # The statement's whole effect landed in the rewritten
                    # literal: nothing remains to run at import.
                    continue
            out_stmts.append(stmt)
        return out_stmts

    def _execute_one_module_stmt(
        self,
        stmt: ast.stmt,
        state: dict[str, Any],
        bindings: dict[str, ast.stmt],
        fn_defs: dict[str, ast.FunctionDef],
    ) -> bool:
        import copy as _copy

        load_names: list[str] = []
        store_names: list[str] = []
        loop_vars: set[str] = set()
        for inner in ast.walk(stmt):
            if isinstance(inner, ast.Name):
                if isinstance(inner.ctx, ast.Load):
                    load_names.append(inner.id)
                elif isinstance(inner.ctx, (ast.Store, ast.Del)):
                    store_names.append(inner.id)
            elif isinstance(inner, (ast.For, ast.AsyncFor)):
                for target in ast.walk(inner.target):
                    if isinstance(target, ast.Name):
                        loop_vars.add(target.id)
            elif isinstance(inner, ast.comprehension):
                for target in ast.walk(inner.target):
                    if isinstance(target, ast.Name):
                        loop_vars.add(target.id)
        builtins_ok = {
            "range",
            "len",
            "str",
            "int",
            "float",
            "bool",
            "list",
            "dict",
            "set",
            "tuple",
            "enumerate",
            "zip",
            "sorted",
            "reversed",
            "min",
            "max",
            "sum",
            "abs",
            "round",
            "isinstance",
            "repr",
            "ord",
            "chr",
        }
        for name in set(load_names):
            if name in loop_vars or name in state or name in fn_defs:
                continue
            if name in self.scan_fn_defs or name in builtins_ok:
                continue
            return False
        # The export is the one mutated or rebound module name: a container
        # the statement loads may be mutated through a method receiver that
        # never appears as a store, and a rebound scalar is the store target
        # itself. A name the statement merely reads - the range bound of the
        # accumulation shape - is no export.
        rebound = sorted({n for n in store_names if n not in loop_vars and n in state})
        containers_read = sorted({n for n in load_names if n in state and isinstance(state[n], (list, dict, set))})
        exports = sorted(set(containers_read) | set(rebound))
        if len(exports) != 1:
            return False
        if any(n not in loop_vars and n not in exports for n in store_names):
            return False
        exported = exports[0]
        if exported not in bindings:
            return False

        lines: list[str] = []
        for name in sorted({n for n in load_names if n in state}):
            value = state[name]
            lines.append("    " + name + " = " + repr(value))
        body_text = ast.unparse(_copy.deepcopy(stmt))
        for line in body_text.splitlines():
            lines.append("    " + line)
        lines.append("    return " + exported)
        prelude: list[str] = []
        for fn in fn_defs.values():
            if getattr(fn, "lineno", 0) < getattr(stmt, "lineno", 0):
                prelude.append(ast.unparse(_copy.deepcopy(fn)))
        probe_src = "\n\n".join(prelude + ["def __ctfe_stmt__():\n" + "\n".join(lines)]) + "\n"
        try:
            from pyscriptc.lower import lower_source

            lowered = lower_source(probe_src, "<ctfe-module-stmt>")
        except Exception:
            return False
        if tget(lowered, "fences"):
            return False
        from pyscriptc.ctfe import execute_function

        fns = {
            tacc(f, "name"): ([tacc(p, "name") for p in tacc(f, "params")], tacc(f, "body"))
            for f in tacc(lowered, "functions")
        }
        if not thas(fns, "__ctfe_stmt__"):
            return False
        globals_table: dict[str, Any] = {}
        result = execute_function("__ctfe_stmt__", [], fns, globals_table)
        if result is MISSING:
            return False
        if not _literal_roundtrips(result):
            return False
        binding = bindings[exported]
        new_value = _literal_ast(result)
        if new_value is None:
            try:
                new_value = ast.parse(repr(result), mode="eval").body
            except (SyntaxError, ValueError):
                return False
        if isinstance(binding, ast.AnnAssign):
            binding.value = new_value
        else:
            binding.value = new_value
        tset(state, exported, result)
        return True

    def _module_const(self, node: ast.expr) -> dict[str, Any] | None:
        """An operand of a module fold: a closed constant, else None.

        A failed attempt rolls the lowering state back: `prelude` temps never
        reach a body at module scope and a partial `locals`/`classes` update
        must not leak into the next statement.
        """
        folded = self._module_fold(node)
        if folded is not None:
            return folded
        saved_locals = dict(self.locals)
        saved_classes = dict(self.classes)
        saved_prelude = self.prelude
        self.prelude = []
        try:
            value = self._expr(node)
        except Fence:
            self.locals = saved_locals
            self.classes = saved_classes
            raise
        finally:
            self.prelude = saved_prelude
        if (
            tacc(value, "kind") not in {"const", "list", "dict"}
            or not _module_closed(value)
            or module_needs_slot(value)
        ):
            self.locals = saved_locals
            self.classes = saved_classes
            return None
        return value

    def _module_set_literal(self, node: ast.Set) -> dict[str, Any] | None:
        """A set of const str or const int is the set list a module list constant already inlines.

        Any other element, a starred element, or a non-constant stays on the ordinary path.
        Duplicates keep the first occurrence. Each use copies the list, so it is a new object.
        """
        if not node.elts or any(isinstance(elt, ast.Starred) for elt in node.elts):
            return None
        kinds: list[str] = []
        for elt in node.elts:
            if not isinstance(elt, ast.Constant) or isinstance(elt.value, bool):
                return None
            if isinstance(elt.value, str):
                kinds.append("str")
            elif isinstance(elt.value, int):
                kinds.append("int")
            else:
                return None
        if len(set(kinds)) != 1:
            return None
        elems: list[dict[str, Any]] = []
        seen: list[Any] = []
        for elt in node.elts:
            value = self._expr(elt)
            if tacc(value, "value") in seen:
                continue
            seen.append(tacc(value, "value"))
            elems.append(value)
        span = span_of(node, self.filename)
        return _set_list_literal(elems, kinds[0], span)


def _literal_ast(value: Any) -> ast.expr | None:
    """The AST spelling of a closed literal, built node by node - the exact
    tree `ast.parse(repr(value), mode="eval")` yields, without the text
    round trip. The repr+parse splice costs a full parse of the rendered
    literal, which dominates the module fold over literal-heavy bindings
    (the repr of a large table is itself a large source). None answers the
    shapes whose repr is not a literal at all - the empty set reparses as a
    `set()` call, a non-finite float as a name - so the caller can fall
    back to the text path and keep its exact legacy answer there.
    """
    if value is None or isinstance(value, (str, bytes, bool)):
        return ast.Constant(value=value)
    if isinstance(value, int):
        if value < 0:
            return ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=-value))
        return ast.Constant(value=value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        import math

        if math.copysign(1.0, value) < 0:
            return ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=-value if value != 0 else 0.0))
        return ast.Constant(value=value)
    if isinstance(value, list):
        elts = [_literal_ast(item) for item in value]
        if any(elt is None for elt in elts):
            return None
        return ast.List(elts=elts, ctx=ast.Load())
    if isinstance(value, tuple):
        elts = [_literal_ast(item) for item in value]
        if any(elt is None for elt in elts):
            return None
        return ast.Tuple(elts=elts, ctx=ast.Load())
    if isinstance(value, set):
        if not value:
            return None
        elts = [_literal_ast(item) for item in value]
        if any(elt is None for elt in elts):
            return None
        return ast.Set(elts=elts, ctx=ast.Load())
    if isinstance(value, dict):
        keys = [_literal_ast(item) for item in value.keys()]
        values = [_literal_ast(item) for item in value.values()]
        if any(key is None for key in keys) or any(item is None for item in values):
            return None
        return ast.Dict(keys=keys, values=values)
    return None


def _literal_roundtrips(value: Any) -> bool:
    """The value reprs as a closed literal the subset types: scalars and
    homogeneous containers of the same. The compile-time execution's answer
    rewrites the module binding's literal in place, so anything without a
    literal spelling (empty containers carry no element type, mixed tuples,
    objects) stays on the ordinary path."""
    if value is None or isinstance(value, (int, float, str, bytes, bool)):
        return True
    if isinstance(value, (list, tuple, set)):
        if isinstance(value, (list, set)) and not value:
            return True
        return all(_literal_roundtrips(item) for item in value)
    if isinstance(value, dict):
        if not value:
            return True
        return all(_literal_roundtrips(k) and _literal_roundtrips(v) for k, v in value.items())
    return False
