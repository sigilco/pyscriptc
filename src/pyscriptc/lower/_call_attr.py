"""Attribute-call lowering, split verbatim from `lower._calls`.

`CallAttrMixin` holds the attribute-call dispatcher (`_call_attr`) plus the
handlers it owns: the `super()` call, the module and package call forms, the
class-alias and named-class calls, the container method families (`list`,
`set`, `dict.keys`), the `str`/`bytes` method rows, the hash, pattern and
match receivers, the `Path` and generator families and the synthetic-class
dispatch. `CallsMixin` composes it, so every method stays reachable as
`self._call_attr(...)` and friends. The module-level helper
`_const_dict_keys` moved with the family so nothing here back-imports
`lower._calls`. Every body below is the code that lived in `lower._calls`,
unchanged: the IR and diagnostics are byte-identical.
"""

from __future__ import annotations

import ast
import copy
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc._irnode import t_leaf
from pyscriptc.builtins import EXCEPTIONS, RESERVED_EXCEPTIONS, method_spec
from pyscriptc.coro import SEND, THROW
from pyscriptc.ir import type_key, types_equal
from pyscriptc.lower._annotations import _type_slug
from pyscriptc.lower._core import (
    Fence,
    _any_accepts,
    _assign,
    _attr,
    _compare,
    _const_bool,
    _const_int,
    _const_none,
    _const_str,
    _dotted,
    _maybe_node_kind,
    _mk_span,
    _mk_type,
    _name,
    _show,
    _type_kind,
)
from pyscriptc.lower._misc_emit import _one_identity_note
from pyscriptc.lower._stdlib_shared import _mod_call, _synth_module
from pyscriptc.reflection import inspect_note, kwargs_call_note, typing_note
from pyscriptc.restlower import (
    _archive_method,
    _email_method,
    _hashlib_method,
    _httpserver_method,
    _lock_method,
    _mk_iter,
    _queue_method,
    _selector_method,
    _socket_method,
    _thread_method,
)
from pyscriptc.restlower import method_spec as synth_method
from pyscriptc.restlower._argparse import _add_argument, _add_parser, _add_subparsers, _parse_args
from pyscriptc.restlower._asyncio import _cfuture_method, _loop_method, _task_method
from pyscriptc.restlower._asyncio_proc import _proc_method
from pyscriptc.restlower._asyncio_server import _server_method
from pyscriptc.restlower._asyncio_streams import _reader_method, _writer_method
from pyscriptc.restlower._asyncio_sync import _prim_method
from pyscriptc.restlower._httpserver import (
    handler_method as _http_handler_method,
)
from pyscriptc.restlower._httpserver import (
    headers_method as _http_headers_method,
)
from pyscriptc.restlower._httpserver import (
    reader_method as _http_reader_method,
)
from pyscriptc.restlower._httpserver import (
    writer_method as _http_writer_method,
)
from pyscriptc.restlower._ndarray import _ndarray_method
from pyscriptc.restlower._popen import _pipe_method, _popen_method
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.tirserde import dict_to_node

# In-place methods per container family: the calls a module-constant
# receiver cannot honour, since each read re-emits the literal (issue #525).
_MUTATING_METHODS = {
    "list": {"append", "clear", "extend", "insert", "pop", "remove", "reverse", "sort"},
    "set": {
        "add",
        "clear",
        "difference_update",
        "discard",
        "intersection_update",
        "pop",
        "remove",
        "symmetric_difference_update",
        "update",
    },
    "dict": {"clear", "move_to_end", "pop", "popitem", "setdefault", "update"},
}


def _get_expect(expect: dict[str, Any] | None, value_type: dict[str, Any]) -> dict[str, Any]:
    """The expectation `dict.get`'s desugared read proves an `Any` element with.

    A plain `d[k]` subscript proves an unresolved element from the read
    site's expected type (the annotation, the call parameter). `tget(d, k, v)`
    lowers to the same subscript inside an `IfExp`, so the call site's
    concrete expectation is the same proof; without one the dict's own
    value type (`any` for `dict[K, Any]`) stands and PS1107 fences the read.
    """
    if _type_kind(value_type) != "any":
        return value_type
    if expect is None:
        return value_type
    if _type_kind(expect) == "any":
        return value_type
    optional: bool = tget(expect, "optional", False)
    if optional:
        return value_type
    return expect


def _contains_node(hay: dict[str, Any], needle: dict[str, Any], negated: bool, span: dict[str, Any]) -> dict[str, Any]:
    """The membership node the dict IR spells."""
    return _ir.contains(dict_to_node(hay), dict_to_node(needle), t_leaf("bool"), _mk_span(span), negated)


def _if_node(
    cond: dict[str, Any],
    then: list[dict[str, Any]],
    else_: list[dict[str, Any]],
    span: dict[str, Any],
) -> dict[str, Any]:
    """The if statement node."""
    return _ir.if_stmt(
        dict_to_node(cond),
        [dict_to_node(item) for item in then],
        [dict_to_node(item) for item in else_],
        _mk_span(span),
    )


def _setitem_node(
    container: dict[str, Any], index: dict[str, Any], value: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The setitem statement node."""
    return _ir.setitem_stmt(dict_to_node(container), dict_to_node(index), dict_to_node(value), _mk_span(span))


def _subscript_node(
    value: dict[str, Any], index: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The subscript read node."""
    return _ir.subscript(dict_to_node(value), dict_to_node(index), _mk_type(typ), _mk_span(span))


def _raise_keyerror(span: dict[str, Any]) -> dict[str, Any]:
    """The bare KeyError raise node."""
    return _ir.raise_stmt("KeyError", _mk_span(span), -1)


def _expr_node(expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The expression statement node."""
    return _ir.expr_stmt(dict_to_node(expr), _mk_span(span))


def _list_node(elems: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The list literal node."""
    return _ir.list_lit([dict_to_node(elem) for elem in elems], _mk_type(typ), _mk_span(span))


def _function_call_node(
    fname: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The call to a lowered class method."""
    return _ir.call(
        _ir.function_callee(fname),
        [dict_to_node(arg) for arg in args],
        _mk_type(typ),
        _mk_span(span),
        "",
        "",
        -1,
    )


def _opt_fill(dest: str, opt_t: dict[str, Any], got: dict[str, Any], span: dict[str, Any]) -> list[dict[str, Any]]:
    """The hit-then-fill setattr pair: the tag first, then the value."""
    target = _name(dest, opt_t, span)
    return [
        _ir.setattr_stmt(dict_to_node(target), "_tag", dict_to_node(_const_bool(True, span)), _mk_span(span)),
        _ir.setattr_stmt(dict_to_node(target), "_val", dict_to_node(got), _mk_span(span)),
    ]


class CallAttrMixin:
    def _type_object_call(self, node: ast.Call, span: dict[str, Any], type_name: str) -> dict[str, Any] | None:
        """`bytes.fromhex(s)` and the type-object staticmethod family (issue #1641).

        The receiver is the type object itself, not a value: a local,
        parameter or binding that shadows the builtin name is the user's
        value, so the intercept only fires when the name resolves to
        nothing else. Methods outside the table fence by name rather than
        fall through to the confusing "not a local or parameter".
        """
        if (
            type_name in self.locals
            or type_name in self.bindings
            or type_name in self.classes
            or type_name in self.sigs
            or type_name in self.class_aliases
        ):
            return None
        attr = node.func.attr
        assert isinstance(node.func, ast.Attribute)
        if (type_name, attr) == ("int", "from_bytes"):
            # from_bytes(bytes, byteorder='big', *, signed=False): the inverse
            # of int.to_bytes. byteorder and signed ride as runtime values so
            # a bad order raises CPython's ValueError instead of fencing, and
            # the keyword spellings land in their positional slots.
            slots: list[ast.expr | None] = [None, None, None]  # bytes, byteorder, signed
            for i, arg in enumerate(node.args):
                if i > 2:
                    self.fail(node, "PS2003", "int.from_bytes takes at most 2 positional arguments")
                tset(slots, i, arg)
            for keyword in node.keywords:
                if keyword.arg is None:
                    self.fail(node, "PS2003", "int.from_bytes **kwargs are not lowered")
                idx = {"byteorder": 1, "signed": 2}.get(keyword.arg or "")
                if idx is None:
                    self.fail(node, "PS2003", f"int.from_bytes has no keyword '{keyword.arg}'")
                if slots[idx] is not None:
                    self.fail(node, "PS2003", f"int.from_bytes got multiple values for '{keyword.arg}'")
                tset(slots, idx, keyword.value)
            if slots[0] is None:
                self.fail(node, "PS2003", "int.from_bytes missing the bytes argument")
            bytes_e = self._expr(slots[0])
            order_e = _const_str("big", span) if slots[1] is None else self._expr(slots[1])
            signed_e = _const_bool(False, span) if slots[2] is None else self._expr(slots[2])
            if tacc(tacc(bytes_e, "type"), "kind") != "bytes":
                self.fail(node, "PS1003", "int.from_bytes argument is bytes")
            self._expect(node, tacc(order_e, "type"), {"kind": "str"}, "int.from_bytes byteorder")
            self._expect(node, tacc(signed_e, "type"), {"kind": "bool"}, "int.from_bytes signed")
            return self._abi_call(
                "int", "from_bytes", [bytes_e, order_e, signed_e], {"kind": "int"}, "ps_int_frombytes", span
            )
        if (type_name, attr) == ("bytes", "fromhex"):
            self._reject_keywords(node)
            if len(node.args) != 1:
                self.fail(node, "PS2003", "bytes.fromhex expects 1 argument(s)")
            arg = self._expr(node.args[0])
            if tacc(tacc(arg, "type"), "kind") != "str":
                self.fail(node, "PS1003", "bytes.fromhex argument is str")
            return self._abi_call("bytes", "fromhex", [arg], {"kind": "bytes"}, "ps_bytes_fromhex", span)
        if (type_name, attr) == ("dict", "fromkeys"):
            self._reject_keywords(node)
            if len(node.args) not in {1, 2}:
                self.fail(node, "PS2003", "dict.fromkeys expects 1-2 argument(s)")
            if len(node.args) == 1:
                self.fail(
                    node,
                    "PS2001",
                    "dict.fromkeys without a default fills None, which the value model "
                    "does not lower; pass the default explicitly",
                )
            # The rewrite is the comprehension `{k: dflt for k in keys}` over
            # both operands pinned left to right into temporaries first: each
            # evaluates once in source order, and the comprehension reads the
            # one pinned default object per key, which is the object sharing
            # CPython's fromkeys shows for a mutable default.
            temps: list[str] = []
            for arg_node in node.args:
                value = self._expr(arg_node)
                temp = self._temp("fk")
                tset(self.locals, temp, tacc(value, "type"))
                self.prelude.append(_assign(temp, value, span))
                temps.append(temp)
            key_name = self._temp("fk")
            comp = ast.fix_missing_locations(
                ast.copy_location(
                    ast.DictComp(
                        key=ast.Name(id=key_name, ctx=ast.Load()),
                        value=ast.Name(id=temps[1], ctx=ast.Load()),
                        generators=[
                            ast.comprehension(
                                target=ast.Name(id=key_name, ctx=ast.Store()),
                                iter=ast.Name(id=temps[0], ctx=ast.Load()),
                                ifs=[],
                                is_async=0,
                            )
                        ],
                    ),
                    node,
                )
            )
            return self._expr(comp)
        self.fail(node, "PS2001", f"{type_name}.{attr} is a type-object method and is not in the lowered subset")
        self.fail(node, "PS2001", f"{type_name}.{attr} is a type-object method and is not in the lowered subset")
        raise AssertionError("unreachable")

    def _hex_keyword_call(
        self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any], kind: str
    ) -> dict[str, Any]:
        """bytes/bytearray hex with sep/bytes_per_sep keyword spellings.

        Python evaluates keyword values in spelling order, not canonical
        parameter order. Every explicit value is pinned as it is spelled, so
        a reversed `bytes_per_sep=..., sep=...` call keeps that side-effect
        order while the runtime call still reads separator then count.
        """
        if len(node.args) > 2:
            self.fail(node, "PS2003", f"{kind}.hex expects 0 to 2 argument(s)")
        names = ["sep", "bytes_per_sep"]
        slots: list[ast.expr | None] = [None, None]
        for index, arg in enumerate(node.args):
            tset(slots, index, arg)
        for keyword in node.keywords:
            if keyword.arg is None:
                self.fail(node, "PS2003", f"{kind}.hex **kwargs are not lowered")
            if keyword.arg not in names:
                self.fail(node, "PS2003", f"{kind}.hex has no keyword '{keyword.arg}'")
            pos = names.index(str(keyword.arg))
            if slots[pos] is not None:
                self.fail(node, "PS2003", f"{kind}.hex got multiple values for argument '{keyword.arg}'")
            tset(slots, pos, keyword.value)

        receiver = self._pin_strict(receiver, self.prelude, span)
        values: list[dict[str, Any] | None] = [None, None]
        for index, arg in enumerate(node.args):
            values[index] = self._pin_strict(self._expr(arg), self.prelude, span)
        for keyword in node.keywords:
            pos = names.index(str(keyword.arg))
            values[pos] = self._pin_strict(self._expr(keyword.value), self.prelude, span)

        sep = values[0]
        step = values[1]
        if sep is not None and tacc(tacc(sep, "type"), "kind") not in {"str", "bytes"}:
            self.fail(node, "PS1003", f"a {kind}.hex separator is a str or bytes")
        if step is not None:
            self._expect(node, tacc(step, "type"), {"kind": "int"}, f"{kind}.hex bytes_per_sep")
        if sep is None:
            # A count without a separator still evaluates the count expression;
            # the digest itself is the unseparated form.
            if kind == "bytearray":
                return self._abi_call("builtins", "bytearray.hex", [receiver], {"kind": "str"}, "ps_ba_hex", span)
            return _ir.call(
                _ir.method_callee(kind, "hex"),
                [dict_to_node(receiver)],
                _mk_type({"kind": "str"}),
                _mk_span(span),
                "",
                "",
                -1,
            )
        if step is None:
            step = _const_int(1, span)
        sep_is_str = _const_int(1 if tacc(tacc(sep, "type"), "kind") == "str" else 0, span)
        if kind == "bytearray":
            return self._abi_call(
                "builtins",
                "bytearray.hex",
                [receiver, sep, step, sep_is_str],
                {"kind": "str"},
                "ps_ba_hex_sep",
                span,
            )
        return _ir.call(
            _ir.method_callee(kind, "hex"),
            [dict_to_node(receiver), dict_to_node(sep), dict_to_node(step), dict_to_node(sep_is_str)],
            _mk_type({"kind": "str"}),
            _mk_span(span),
            "",
            "",
            -1,
        )

    def _call_attr(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        enum_call = self._enum_member_call(node, span)
        if enum_call is not None:
            return enum_call
        if (
            isinstance(node.func.value, ast.Call)
            and isinstance(node.func.value.func, ast.Name)
            and node.func.value.func.id == "super"
        ):
            return self._super_call(node, span)
        if node.func.attr in {"copy", "items", "keys", "values"} and self._is_environ(node.func.value):
            # `os.environ.copy()` / `.items()` (issue #1819): the process
            # environment materializes as a str:str snapshot map at the call
            # site. CPython's environ is a live view; the snapshot matches
            # how the consumers read it (a copy they mutate or iterate), the
            # documented divergence. items() is the list-of-tuples the dict
            # spelling answers in this subset, so iteration, sorted() and
            # membership all ride the existing machinery. keys() and values()
            # answer the same snapshot's halves as the list the dict rows do.
            self._reject_keywords(node)
            if node.args:
                self.fail(node, "PS2003", f"os.environ.{node.func.attr} expects 0 argument(s)")
            str_t: dict[str, Any] = {"kind": "str"}
            str_pair = {"kind": "dict", "key": dict(str_t), "value": dict(str_t)}
            materialized = self._abi_call("os", "environ.copy", [], str_pair, "ps_os_environ_copy", span)
            if node.func.attr == "copy":
                return materialized
            if node.func.attr in {"keys", "values"}:
                half = {"kind": "list", "elem": dict(str_t)}
                return self._abi_call(
                    "builtins", "dict." + node.func.attr, [materialized], half, "ps_dict_" + node.func.attr, span
                )
            elem = self._tuple_type([dict(str_t), dict(str_t)], node)
            return self._abi_call(
                "builtins", "dict.items", [materialized], {"kind": "list", "elem": elem}, "ps_dict_items", span
            )
        if node.func.attr == "setdefault" and self._is_environ(node.func.value):
            # `os.environ.setdefault(k, default)` is always a str: the
            # existing value when the key is set, the stored default otherwise.
            # Unlike dict.setdefault the environ spelling requires both
            # arguments - CPython raises TypeError for the one-arg form.
            self._reject_keywords(node)
            if len(node.args) != 2:
                self.fail(node, "PS2003", "os.environ.setdefault expects 2 arguments")
            args = [self._expr(arg) for arg in node.args]
            for arg in args:
                if tacc(tacc(arg, "type"), "kind") != "str":
                    self.fail(node, "PS1003", "os.environ.setdefault takes str arguments")
            return self._abi_call("os", "environ.setdefault", args, {"kind": "str"}, "ps_os_env_setdefault", span)
        if node.func.attr == "get" and self._is_environ(node.func.value):
            # `os.environ.get(k, default)` is always a str. The 1-arg form
            # returns the tagged `str | None`, like `os.getenv(k)`.
            self._reject_keywords(node)
            if len(node.args) not in {1, 2}:
                self.fail(node, "PS2003", "os.environ.get expects 1-2 argument(s)")
            args = [self._expr(arg) for arg in node.args]
            for arg in args:
                if tacc(tacc(arg, "type"), "kind") != "str":
                    self.fail(node, "PS1003", "os.environ.get takes str arguments")
            if len(args) == 2:
                return self._abi_call("os", "environ.get", args, {"kind": "str"}, "ps_os_getenv_or", span)
            return self._opt_env_get(node, args[0], span)
        resolved = self._resolve_module(node.func)
        if resolved is not None:
            dotted, module, member, status = resolved
            # boxed:begin
            if status == "island":
                return self._island_call(node, span, module, member, expect)
            # boxed:end
            if status == "erased":
                note = typing_note(member)
                if note is not None:
                    self.fail(node, "PS2002", note)
                self.fail(node, "PS2002", f"{dotted} is a typing name and is not a value")
            if status == "pkg":
                item = self._pkg_item(node, module, member)
                if tacc(item, "kind") == "class":
                    name = str(tacc(item, "name"))
                    if tget(item, "island"):
                        # boxed:begin
                        if self.program and self._boxed_cross_module_island():
                            owner = str(tget(item, "module") or module)
                            return self._island_floor_class_call(node, span, owner, name, expect)
                        self.fail(
                            node,
                            "PS2002",
                            f"{module}.{name} runs on the island floor of its own module, and calling it "
                            "crosses a package boundary into it. Compile the tree as a program "
                            "(--program --fallback=cpython) so the whole program runs island-side, "
                            "or make the class lower natively.",
                        )
                        # boxed:end
                    # `pkg.mod.Class(...)` spells the class through the module,
                    # so no from-import ever installed its export: install it
                    # here the way `_bind_one_export` does for the named form.
                    pending: list[Fence] = []
                    self._install_class_export(name, item, node, pending, module)
                    if pending:
                        raise pending[0]
                    return self._construct(node, span, name)
                if tacc(item, "kind") != "func":
                    self.fail(node, "PS2002", f"{dotted} is not a function")
                pending: list[Fence] = []
                self._install_return_class(module, tacc(item, "return"), node, pending)
                if pending:
                    raise pending[0]
                return self._linked_call(node, span, item, dotted, expect)
            if status == "queued":
                self._queued(node, dotted)
            if status != "lowered":
                note = inspect_note(member) if module == "inspect" else None
                if note is not None:
                    self.fail(node, "PS2001", note)
                self.fail(node, "PS2001", f"{dotted} is not in the lowered subset of {module}")
            return self._module_call(node, span, module, member, expect)
        if isinstance(node.func.value, ast.Name):
            bound = self.bindings.get(node.func.value.id)
            # boxed:begin
            if bound is not None and bound.kind == "island":
                return self._island_call(node, span, bound.module, node.func.attr, expect)
            if bound is not None and bound.kind == "island_member":
                target_mod = f"{bound.module}.{bound.attr}" if bound.attr else bound.module
                return self._island_call(node, span, target_mod, node.func.attr, expect)
            # boxed:end
            if bound is not None and bound.kind == "module" and self._ffi_module(bound.module) is not None:
                return self._ffi_call(node, span, bound.module, node.func.attr)
        named = None
        if isinstance(node.func.value, ast.Name):
            named = self.class_aliases.get(node.func.value.id, node.func.value.id)
            if named == "cls" and self.cls_class is not None:
                # `cls.method(...)` inside a classmethod (issue #447): the
                # receiver is the method's own class.
                named = self.cls_class
        if named is not None and named in self.classes:
            return self._named_class_call(node, span, named)
        if (
            isinstance(node.func.value, ast.Name)
            and node.func.value.id == "cls"
            and self.cls_class is not None
            and node.func.attr == self.cls_class
            and not node.keywords
        ):
            # `cls(...)` inside a classmethod constructs the receiver class:
            # the id names the class, so the call site is its constructor.
            return self._construct(node, span, self.cls_class)
        const = self._module_const_container(node.func.value)
        if const is not None:
            name, typ = const
            family = "set" if tget(typ, "set") else tacc(typ, "kind")
            if node.func.attr in _MUTATING_METHODS.get(family, ()):
                self.fail(
                    node,
                    "PS2002",
                    f"{name} is a module-scope constant: every read is a fresh copy, so "
                    f"{_dotted(node.func)} mutates a container nothing keeps — "
                    f"{_one_identity_note(name, typ)}",
                )
        if isinstance(node.func.value, ast.Name) and node.func.value.id in {
            "str",
            "bytes",
            "int",
            "float",
            "bool",
            "list",
            "dict",
            "set",
            "frozenset",
            "tuple",
        }:
            type_call = self._type_object_call(node, span, node.func.value.id)
            if type_call is not None:
                return type_call
        memoryview_hex = False
        if (
            node.func.attr == "hex"
            and isinstance(node.func.value, ast.Call)
            and isinstance(node.func.value.func, ast.Name)
            and node.func.value.func.id == "memoryview"
        ):
            # `memoryview(data).hex()` reads the contiguous input exactly once.
            # When the view object is never exposed, erasing the constructor
            # reuses the bytes or bytearray hex lane with no user-visible effect
            # for the sources this lane accepts.
            candidate = node.func.value
            if len(candidate.args) != 1 or candidate.keywords:
                self.fail(node, "PS2002", "memoryview hex digests are lowered for one bytes or bytearray source")
            node.func.value = candidate.args[0]
            memoryview_hex = True
        receiver = self._expr(node.func.value)
        if memoryview_hex and tacc(tacc(receiver, "type"), "kind") not in {"bytes", "bytearray"}:
            self.fail(node, "PS2002", "memoryview hex digests are lowered for bytes or bytearray sources")
        # boxed:begin
        if tget(tacc(receiver, "type"), "island"):
            return self._island_method_call(node, span, receiver, expect)
        # boxed:end
        if tget(tacc(receiver, "type"), "handle"):
            # A handle method (issue #1343): the manifest's `[[method]]` row
            # for the receiver's handle names the thunk and the signature.
            return self._ffi_method_call(node, span, receiver)
        if tacc(tacc(receiver, "type"), "kind") == "class" and tget(tacc(receiver, "type"), "name") == "ArgParser":
            # argparse parser methods need the lowerer state, so they have a
            # handler instead of a fixed method row.
            if node.func.attr == "add_argument":
                return _add_argument(self, node, span, receiver)
            if node.func.attr == "parse_args":
                return _parse_args(self, node, span, receiver)
            if node.func.attr == "add_subparsers":
                return _add_subparsers(self, node, span, receiver)
            self.fail(node, "PS2003", f"ArgParser.{node.func.attr} is not lowered")
        if tacc(tacc(receiver, "type"), "kind") == "class" and tget(tacc(receiver, "type"), "name") == "SubParsers":
            if node.func.attr == "add_parser":
                return _add_parser(self, node, span, receiver)
            self.fail(node, "PS2003", f"SubParsers.{node.func.attr} is not lowered")
        if tacc(tacc(receiver, "type"), "kind") == "class" and tget(tacc(receiver, "type"), "name") == "Path":
            if node.func.attr in {"__enter__", "__exit__"}:
                return self._path_context(node, span, receiver)
        if tget(tacc(receiver, "type"), "kind") == "class" and node.func.attr in {"throw", "close"}:
            frame = self.classes.get(str(tget(tacc(receiver, "type"), "name")))
            if frame is not None and tget(frame, "coro") == "generator":
                if node.func.attr == "throw":
                    return self._gen_throw(node, span, receiver)
                return self._gen_close(node, span, receiver)
        if tget(tacc(receiver, "type"), "kind") == "class" and node.func.attr == "athrow":
            frame = self.classes.get(str(tget(tacc(receiver, "type"), "name")))
            if frame is not None and tget(frame, "coro") == "async_generator":
                return self._agen_athrow(node, span, receiver)
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "__alloc__":
            # CPython exposes its implementation-specific allocation size here;
            # the runtime answers its own sequence capacity, honestly not
            # CPython's exact schedule.
            self._reject_keywords(node)
            if node.args:
                self.fail(node, "PS2003", "bytearray.__alloc__ expects 0 argument(s)")
            return self._abi_call("builtins", "bytearray.__alloc__", [receiver], {"kind": "int"}, "ps_ba_alloc", span)
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr in {
            "copy",
            "upper",
            "lower",
            "hex",
            "strip",
            "lstrip",
            "rstrip",
        }:
            # The transformation family (issue #2477): copy/upper/lower/strip
            # answer fresh bytearrays, hex the str digest. strip's chars
            # argument is a bytes or bytearray; absent, the whitespace form.
            attr = node.func.attr
            if attr == "hex" and node.keywords:
                return self._hex_keyword_call(node, span, receiver, "bytearray")
            self._reject_keywords(node)
            nullary = {"copy", "upper", "lower"}
            if attr in nullary and node.args:
                self.fail(node, "PS2003", f"bytearray.{attr} expects 0 argument(s)")
            if attr == "hex" and len(node.args) > 2:
                self.fail(node, "PS2003", "bytearray.hex expects 0 to 2 argument(s)")
            if attr in {"strip", "lstrip", "rstrip"} and len(node.args) > 1:
                self.fail(node, "PS2003", f"bytearray.{attr} expects 0 or 1 argument(s)")
            if attr == "hex":
                if not node.args:
                    return self._abi_call("builtins", "bytearray.hex", [receiver], {"kind": "str"}, "ps_ba_hex", span)
                sep = self._expr(node.args[0])
                if tacc(tacc(sep, "type"), "kind") not in {"str", "bytes"}:
                    self.fail(node, "PS1003", "a bytearray.hex separator is a str or bytes")
                if len(node.args) == 2:
                    step = self._expr(node.args[1])
                    self._expect(node, tacc(step, "type"), {"kind": "int"}, "bytearray.hex bytes_per_sep")
                else:
                    step = _const_int(1, span)
                sep_is_str = _const_int(1 if tacc(tacc(sep, "type"), "kind") == "str" else 0, span)
                return self._abi_call(
                    "builtins",
                    "bytearray.hex",
                    [receiver, sep, step, sep_is_str],
                    {"kind": "str"},
                    "ps_ba_hex_sep",
                    span,
                )
            if attr in nullary:
                return self._abi_call(
                    "builtins", f"bytearray.{attr}", [receiver], {"kind": "bytearray"}, f"ps_ba_{attr}", span
                )
            if not node.args:
                return self._abi_call(
                    "builtins", f"bytearray.{attr}", [receiver], {"kind": "bytearray"}, f"ps_ba_{attr}", span
                )
            chars = self._expr(node.args[0])
            ck = tacc(tacc(chars, "type"), "kind")
            if ck != "bytes":
                self.fail(node, "PS1003", f"a bytearray.{attr} chars argument is a bytes")
            return self._abi_call(
                "builtins", f"bytearray.{attr}", [receiver, chars], {"kind": "bytearray"}, f"ps_ba_{attr}_chars", span
            )
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr in {"split", "rsplit"}:
            # split/rsplit (issue #2477): the pieces are fresh bytearrays in
            # a list, the same scan disciplines the str/bytes driver proves.
            # The whitespace form (sep=None) and the keyword spellings fence.
            self._reject_keywords(node)
            attr = node.func.attr
            if len(node.args) > 2:
                self.fail(node, "PS2003", f"bytearray.{attr} expects 0 to 2 argument(s)")
            # The no-separator form is the ASCII whitespace scan; a literal
            # None first argument spells the same shape.
            if not node.args or (isinstance(node.args[0], ast.Constant) and node.args[0].value is None):
                if len(node.args) == 2:
                    maxsplit = self._expr(node.args[1])
                    self._expect(node, tacc(maxsplit, "type"), {"kind": "int"}, f"bytearray.{attr} maxsplit")
                else:
                    maxsplit = _const_int(-1, span)
                return self._abi_call(
                    "builtins",
                    f"bytearray.{attr}",
                    [receiver, maxsplit],
                    {"kind": "list", "elem": {"kind": "bytearray"}},
                    f"ps_ba_{attr}_ws",
                    span,
                )
            needle = self._expr(node.args[0])
            nk = tacc(tacc(needle, "type"), "kind")
            if nk not in {"bytes", "bytearray"}:
                self.fail(node, "PS1003", f"a bytearray.{attr} separator is a bytes or bytearray")
            if len(node.args) == 2:
                maxsplit = self._expr(node.args[1])
                self._expect(node, tacc(maxsplit, "type"), {"kind": "int"}, f"bytearray.{attr} maxsplit")
            else:
                maxsplit = _const_int(-1, span)
            sym = f"ps_ba_{attr}" if nk == "bytes" else f"ps_ba_{attr}_ba"
            return self._abi_call(
                "builtins",
                f"bytearray.{attr}",
                [receiver, needle, maxsplit],
                {"kind": "list", "elem": {"kind": "bytearray"}},
                sym,
                span,
            )
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "replace":
            # replace (issue #2477): a fresh bytearray, never in place. Both
            # needles are a bytes or bytearray in any mix; the count caps.
            self._reject_keywords(node)
            if len(node.args) not in {2, 3}:
                self.fail(node, "PS2003", "bytearray.replace expects 2 or 3 argument(s)")
            old = self._expr(node.args[0])
            new = self._expr(node.args[1])
            ok = tacc(tacc(old, "type"), "kind")
            nk = tacc(tacc(new, "type"), "kind")
            if ok not in {"bytes", "bytearray"} or nk not in {"bytes", "bytearray"}:
                self.fail(node, "PS1003", "bytearray.replace needles are a bytes or bytearray")
            if len(node.args) == 3:
                maxcount = self._expr(node.args[2])
                self._expect(node, tacc(maxcount, "type"), {"kind": "int"}, "bytearray.replace count")
            else:
                maxcount = _const_int(-1, span)
            if ok == "bytearray" and nk == "bytearray":
                sym = "ps_ba_replace_ba_ba"
            elif ok == "bytearray":
                sym = "ps_ba_replace_oldba"
            elif nk == "bytearray":
                sym = "ps_ba_replace_newba"
            else:
                sym = "ps_ba_replace"
            return self._abi_call(
                "builtins",
                "bytearray.replace",
                [receiver, old, new, maxcount],
                {"kind": "bytearray"},
                sym,
                span,
            )
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr in {"startswith", "endswith"}:
            # The prefix/suffix tests (issue #2477): byte comparisons over
            # the contiguous cells. The tuple form and the start/end bounds
            # fence for now.
            self._reject_keywords(node)
            attr = node.func.attr
            if len(node.args) != 1:
                self.fail(node, "PS2003", f"bytearray.{attr} expects 1 argument(s)")
            needle = self._expr(node.args[0])
            nk = tacc(tacc(needle, "type"), "kind")
            if nk not in {"bytes", "bytearray"}:
                self.fail(node, "PS1003", f"a bytearray.{attr} argument is a bytes or bytearray")
            sym = f"ps_ba_{attr}" if nk == "bytes" else f"ps_ba_{attr}_ba"
            return self._abi_call("builtins", f"bytearray.{attr}", [receiver, needle], {"kind": "bool"}, sym, span)
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr in {"insert", "remove", "reverse"}:
            # insert/remove/reverse (issue #2477): the in-place mutation
            # shapes. The byte argument range-checks in the runtime op;
            # reverse needs no argument at all.
            self._reject_keywords(node)
            attr = node.func.attr
            want = 2 if attr == "insert" else (1 if attr == "remove" else 0)
            if len(node.args) != want:
                self.fail(node, "PS2003", f"bytearray.{attr} expects {want} argument(s)")
            args = [self._expr(arg) for arg in node.args]
            for arg in args:
                if tacc(tacc(arg, "type"), "kind") != "int":
                    self.fail(node, "PS1003", f"a bytearray.{attr} argument is an int")
            sym = {"insert": "ps_ba_insert", "remove": "ps_ba_remove", "reverse": "ps_seq_reverse"}[attr]
            call = self._abi_call("builtins", f"bytearray.{attr}", [receiver, *args], {"kind": "none"}, sym, span)
            self.prelude.append(_expr_node(call, span))
            return _const_none(span)
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "decode":
            # `ba.decode(enc)` (issue #2477): the byte cells decode through
            # the same validation discipline the bytes form carries, the
            # encoding compile-time-fixed like the bytes form's.
            self._reject_keywords(node)
            args = [self._expr(arg) for arg in node.args]
            sym = "ps_ba_decode"
            if args:
                enc = args[0]
                value = str(tget(enc, "value", "")).lower().replace("-", "").replace("_", "")
                if tacc(enc, "kind") != "const" or value not in {"utf8", "latin1", "iso88591", "ascii", "usascii"}:
                    self.fail(
                        node, "PS2003", "bytearray.decode lowers the 'utf-8', 'latin-1' and 'ascii' encodings only"
                    )
                if value in {"ascii", "usascii"}:
                    sym = "ps_ba_decode_ascii"
                if value in {"latin1", "iso88591"}:
                    sym = "ps_ba_decode_latin1"
            return self._abi_call("builtins", "bytearray.decode", [receiver], {"kind": "str"}, sym, span)
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr in {
            "find",
            "rfind",
            "index",
            "rindex",
            "count",
        }:
            # The scan family (issue #2477): the contiguous byte cells are
            # the buffer the KMP bytes scans already walk. The needle is a
            # bytes pair, a bytearray sequence or the byte-value int; the
            # bounds clamp like the bytes forms'.
            self._reject_keywords(node)
            attr = node.func.attr
            if not 1 <= len(node.args) <= 3:
                self.fail(node, "PS2003", f"bytearray.{attr} expects 1 to 3 argument(s)")
            args = [self._expr(arg) for arg in node.args]
            needle = args[0]
            nk = tacc(tacc(needle, "type"), "kind")
            if nk not in {"bytes", "bytearray", "int"}:
                self.fail(node, "PS1003", f"a bytearray.{attr} needle is a bytes, bytearray or int")
            for extra in args[1:]:
                self._expect(node, tacc(extra, "type"), {"kind": "int"}, f"bytearray.{attr} bound")
            start = args[1] if len(args) >= 2 else _const_int(0, span)
            end = args[2] if len(args) == 3 else _const_int(9223372036854775807, span)
            if nk == "int":
                # The byte-value needle: a one-byte scan with CPython's
                # range ValueError, the same bounds discipline.
                sym = f"ps_ba_{attr}_int"
            else:
                sym = f"ps_ba_{attr}_range" if nk == "bytes" else f"ps_ba_{attr}_range_ba"
            return self._abi_call(
                "builtins", f"bytearray.{attr}", [receiver, needle, start, end], {"kind": "int"}, sym, span
            )
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "clear":
            # `ba.clear()` (issue #2477): empties in place - every alias
            # observes the empty sequence, the aliasing discipline in-place
            # mutation carries.
            self._reject_keywords(node)
            if node.args:
                self.fail(node, "PS2003", "bytearray.clear expects 0 argument(s)")
            call = self._abi_call("builtins", "bytearray.clear", [receiver], {"kind": "none"}, "ps_ba_clear", span)
            self.prelude.append(_expr_node(call, span))
            return _const_none(span)
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "pop":
            # `ba.pop(i)` / `ba.pop()`: the byte leaves and answers widened,
            # the default index being CPython's -1.
            self._reject_keywords(node)
            if len(node.args) > 1:
                self.fail(node, "PS2003", "bytearray.pop expects 0 or 1 argument(s)")
            pop_args = [dict_to_node(receiver)]
            if node.args:
                index = self._expr(node.args[0])
                if tacc(tacc(index, "type"), "kind") != "int":
                    self.fail(node, "PS1003", "a bytearray index is int")
                pop_args.append(dict_to_node(index))
            else:
                pop_args.append(dict_to_node(_const_int(-1, span)))
            return _ir.call(
                _ir.module_callee("builtins", "bytearray.pop"),
                pop_args,
                _mk_type({"kind": "int"}),
                _mk_span(span),
                "ps_ba_pop",
                "",
                -1,
            )
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "extend":
            # `ba.extend(src)` (issue #2477): the two buffer shapes compile -
            # a bytearray source extends through the sequence machinery
            # verbatim (same elem-1 cells), a bytes source bulk-appends
            # through the pair marshalling. The int-list form and the
            # arbitrary iterable fall through to the island.
            self._reject_keywords(node)
            if len(node.args) != 1:
                self.fail(node, "PS2003", "bytearray.extend expects 1 argument(s)")
            src_arg = self._expr(node.args[0])
            src_kind = tacc(tacc(src_arg, "type"), "kind")
            if src_kind == "bytearray":
                call = self._abi_call(
                    "builtins", "bytearray.extend", [receiver, src_arg], {"kind": "none"}, "ps_seq_extend", span
                )
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            if src_kind == "bytes":
                call = self._abi_call(
                    "builtins", "bytearray.extend", [receiver, src_arg], {"kind": "none"}, "ps_ba_extend_buf", span
                )
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            self.fail(node, "PS2002", "bytearray.extend is lowered for a bytes or bytearray source")
        if tacc(tacc(receiver, "type"), "kind") == "bytearray" and node.func.attr == "append":
            # `ba.append(x)` (issue #2477): the byte push. The receiver reads
            # once and the mutation lands on the same sequence the container
            # holds, the aliasing discipline the stable header carries. The
            # range check rides the runtime op. Every other bytearray method
            # falls through to the generic dispatch - the island answers it
            # correctly until its slice lands.
            self._reject_keywords(node)
            if len(node.args) != 1:
                self.fail(node, "PS2003", "bytearray.append expects 1 argument(s)")
            value = self._expr(node.args[0])
            if tacc(tacc(value, "type"), "kind") != "int":
                self.fail(node, "PS1003", "bytearray.append takes an int")
            push = _ir.call(
                _ir.module_callee("builtins", "bytearray.append"),
                [dict_to_node(receiver), dict_to_node(value)],
                _mk_type({"kind": "none"}),
                _mk_span(span),
                "ps_ba_append",
                "",
                -1,
            )
            self.prelude.append(_expr_node(push, span))
            return _const_none(span)
        if tacc(tacc(receiver, "type"), "kind") == "list" and tget(tacc(receiver, "type"), "set"):
            return self._set_method(node, span, receiver)
        if tacc(tacc(receiver, "type"), "kind") == "list":
            return self._list_method(node, span, receiver)
        kind = tacc(tacc(receiver, "type"), "kind")
        if kind in {"str", "bytes", "int", "float"}:
            attr = node.func.attr
            if kind == "bytes" and attr == "hex" and node.keywords:
                return self._hex_keyword_call(node, span, receiver, kind)
            if attr == "splitlines" and node.keywords:
                # splitlines(keepends=True) reorders into the positional bool
                # the lowering already carries.
                if node.args or len(node.keywords) != 1 or node.keywords[0].arg != "keepends":
                    self.fail(node, "PS2003", f"{kind}.splitlines accepts only keepends=")
                rewritten = ast.copy_location(
                    ast.Call(func=node.func, args=[node.keywords[0].value], keywords=[]), node
                )
                ast.fix_missing_locations(rewritten)
                return self._expr(rewritten, expect)
            if attr in {"split", "rsplit"} and node.keywords:
                # split(sep, maxsplit): the keyword spellings reorder into the
                # positional slots the lowering already carries. `maxsplit`
                # alone asks for the whitespace form with a cap, which the
                # positional spelling cannot express either - it stays fenced.
                names = ["sep", "maxsplit"]
                slots: list[ast.expr | None] = list(node.args)  # type: ignore[misc]
                for keyword in node.keywords:
                    if keyword.arg not in names:
                        self.fail(node, "PS2003", f"{kind}.{attr} keyword {keyword.arg} is not lowered")
                    pos = names.index(str(keyword.arg))
                    while len(slots) <= pos:
                        slots.append(None)
                    if pos < len(node.args) or slots[pos] is not None:
                        self.fail(node, "PS2003", f"{kind}.{attr} got multiple values for argument '{keyword.arg}'")
                    tset(slots, pos, keyword.value)
                if any(slot is None for slot in slots) or not slots or slots[0] is None:
                    self.fail(node, "PS2003", f"{kind}.{attr} keyword spelling needs sep")
                rewritten = ast.copy_location(
                    ast.Call(func=node.func, args=[slot for slot in slots if slot is not None], keywords=[]), node
                )
                ast.fix_missing_locations(rewritten)
                return self._expr(rewritten, expect)
            if attr in {"startswith", "endswith"} and len(node.args) == 1 and isinstance(node.args[0], ast.Tuple):
                # s.startswith((a, b)) is a or-chain of scalar calls; the empty
                # tuple is constant False per CPython.
                elts = node.args[0].elts
                if not elts:
                    return _const_bool(False, span)
                rewritten = ast.BoolOp(
                    op=ast.Or(),
                    values=[ast.Call(func=node.func, args=[elt], keywords=[]) for elt in elts],
                )
                for sub in ast.walk(rewritten):
                    sub.lineno, sub.col_offset = node.lineno, node.col_offset
                    sub.end_lineno, sub.end_col_offset = node.end_lineno, node.end_col_offset
                return self._expr(rewritten, expect)
            if attr in {"partition", "rpartition"}:
                # The result is a 3-tuple of the receiver's kind; it materializes
                # as the synthetic tuple_3 class, like zip/enumerate pairs.
                self._reject_keywords(node)
                if len(node.args) != 1:
                    self.fail(node, "PS2003", f"{kind}.{attr} expects 1 argument(s)")
                sep = self._expr(node.args[0])
                self._expect(node, tacc(sep, "type"), {"kind": kind}, f"{kind}.{attr} separator")
                typ = self._tuple_type([{"kind": kind}] * 3, node)
                return _ir.call(
                    _ir.method_callee(kind, attr, str(tacc(typ, "name"))),
                    [dict_to_node(receiver), dict_to_node(sep)],
                    _mk_type(typ),
                    _mk_span(span),
                    "",
                    "",
                    -1,
                )
            if attr == "format" and kind == "str":
                # Same engine as `%`; arg layout is [kwarg names, positionals, kwarg values].
                if any(keyword.arg is None for keyword in node.keywords):
                    self.fail(node, "PS2003", "str.format **kwargs are not lowered")
                names = [_const_str(str(keyword.arg), span) for keyword in node.keywords]
                tail = [self._expr(arg) for arg in node.args]
                tail += [self._expr(keyword.value) for keyword in node.keywords]
                for arg in tail:
                    a_type = tacc(arg, "type")
                    if tacc(a_type, "kind") == "dict":
                        if tacc(tacc(a_type, "key"), "kind") not in {"int", "str"} or tacc(
                            tacc(a_type, "value"), "kind"
                        ) not in {
                            "int",
                            "float",
                            "str",
                            "bytes",
                        }:
                            self.fail(node, "PS2002", "str.format needs scalar dict keys and values")
                    elif tacc(a_type, "kind") not in {"int", "float", "str", "bool", "bytes"}:
                        self.fail(node, "PS2004", f"str.format of {_show(tacc(arg, 'type'))} is not lowered")
                expr = self._abi_call(
                    "builtins", "format", [receiver, *names, *tail], {"kind": "str"}, "ps_str_format", span
                )
                tset(expr, "format_style", "dot")
                tset(expr, "format_kwnames", len(node.keywords))
                return expr
            if kind == "float" and attr == "as_integer_ratio":
                self._reject_keywords(node)
                if node.args:
                    self.fail(node, "PS2003", "float.as_integer_ratio expects 0 argument(s)")
                typ = self._tuple_type([{"kind": "int"}, {"kind": "int"}], node)
                return _ir.call(
                    _ir.method_callee(kind, attr, str(tacc(typ, "name"))),
                    [dict_to_node(receiver)],
                    _mk_type(typ),
                    _mk_span(span),
                    "",
                    "",
                    -1,
                )
            if kind == "int" and attr == "as_integer_ratio":
                # int.as_integer_ratio is (n, 1): the pair materializes as
                # the synthetic tuple class, like the partition triple.
                self._reject_keywords(node)
                if node.args:
                    self.fail(node, "PS2003", "int.as_integer_ratio expects 0 argument(s)")
                typ = self._tuple_type([{"kind": "int"}, {"kind": "int"}], node)
                return _ir.call(
                    _ir.method_callee(kind, attr, str(tacc(typ, "name"))),
                    [dict_to_node(receiver)],
                    _mk_type(typ),
                    _mk_span(span),
                    "",
                    "",
                    -1,
                )
            if kind == "int" and attr == "to_bytes":
                # to_bytes(length=1, byteorder='big', *, signed=False): the
                # order and the sign flag ride the call as runtime values so
                # a bad order raises CPython's ValueError instead of fencing.
                if len(node.args) > 2:
                    self.fail(node, "PS2003", "int.to_bytes takes at most 2 positional arguments")
                slots: list[ast.expr | None] = [None, None, None]  # length, byteorder, signed
                for i, arg in enumerate(node.args):
                    tset(slots, i, arg)
                for keyword in node.keywords:
                    if keyword.arg is None:
                        self.fail(node, "PS2003", "int.to_bytes **kwargs are not lowered")
                    idx = {"byteorder": 1, "signed": 2}.get(keyword.arg or "")
                    if idx is None:
                        self.fail(node, "PS2003", f"int.to_bytes has no keyword '{keyword.arg}'")
                    if slots[idx] is not None:
                        self.fail(node, "PS2003", f"int.to_bytes got multiple values for '{keyword.arg}'")
                    tset(slots, idx, keyword.value)
                length_e = _const_int(1, span) if slots[0] is None else self._expr(slots[0])
                order_e = _const_str("big", span) if slots[1] is None else self._expr(slots[1])
                signed_e = _const_bool(False, span) if slots[2] is None else self._expr(slots[2])
                self._expect(node, tacc(length_e, "type"), {"kind": "int"}, "int.to_bytes length")
                self._expect(node, tacc(order_e, "type"), {"kind": "str"}, "int.to_bytes byteorder")
                self._expect(node, tacc(signed_e, "type"), {"kind": "bool"}, "int.to_bytes signed")
                return _ir.call(
                    _ir.method_callee(kind, attr),
                    [dict_to_node(receiver), dict_to_node(length_e), dict_to_node(order_e), dict_to_node(signed_e)],
                    _mk_type({"kind": "bytes"}),
                    _mk_span(span),
                    "",
                    "",
                    -1,
                )
            self._reject_keywords(node)
            args = [self._expr(arg) for arg in node.args]
            if attr in {"encode", "decode"} and args:
                enc = args[0]
                value = str(tget(enc, "value", "")).lower().replace("-", "").replace("_", "")
                if tacc(enc, "kind") != "const" or value not in {"utf8", "latin1", "iso88591", "ascii", "usascii"}:
                    self.fail(node, "PS2003", f"{kind}.{attr} lowers the 'utf-8', 'latin-1' and 'ascii' encodings only")
                if value in {"ascii", "usascii"}:
                    node.func.attr = attr + "_ascii"
                if value in {"latin1", "iso88591"}:
                    # The encoding choice is compile-time information the
                    # emitter cannot read back from the runtime argument,
                    # so the callee name carries it, the way find_from
                    # carries the start parameter's presence.
                    node.func.attr = attr + "_latin1"
            if attr in {"startswith", "endswith"} and len(args) in {2, 3}:
                # The affix forms with [start [, end]] bounds. The indexes
                # are code points for str and bytes for bytes, with the same
                # wrapping/clamping the ranged search helpers carry.
                self._expect(node, tacc(args[0], "type"), {"kind": kind}, f"{kind}.{attr} affix")
                for extra in args[1:]:
                    self._expect(node, tacc(extra, "type"), {"kind": "int"}, f"{kind}.{attr} bound")
                if len(args) == 2:
                    args = [*args, _const_int(9223372036854775807, span)]
                prefix = "str" if kind == "str" else "buf"
                return self._abi_call(
                    "builtins",
                    f"{kind}.{attr}_range",
                    [receiver, *args],
                    {"kind": "bool"},
                    f"ps_{prefix}_{attr}_range",
                    span,
                )
            if attr in {"find", "rfind", "index", "rindex", "count"} and len(args) in {2, 3}:
                # The search family with [start [, end]] slice bounds
                # (issues #1246, #1641): the runtime's range scan wraps and
                # clamps both bounds like a subscript, in code points for
                # str and bytes for bytes. The end defaults to the length,
                # which INT64_MAX clamps down to.
                self._expect(node, tacc(args[0], "type"), {"kind": kind}, f"{kind}.{attr} needle")
                for extra in args[1:]:
                    self._expect(node, tacc(extra, "type"), {"kind": "int"}, f"{kind}.{attr} bound")
                if len(args) == 2:
                    args = [*args, _const_int(9223372036854775807, span)]
                prefix = "str" if kind == "str" else "buf"
                return self._abi_call(
                    "builtins",
                    f"{kind}.{attr}_range",
                    [receiver, *args],
                    {"kind": "int"},
                    f"ps_{prefix}_{attr}_range",
                    span,
                )
            spec = method_spec(tacc(receiver, "type"), node.func.attr, [tacc(arg, "type") for arg in args])
            if spec is None:
                self.fail(node, "PS2001", f"call of attribute is not lowered ({_dotted(node.func)})")
            return _ir.call(
                _ir.method_callee(kind, node.func.attr),
                [dict_to_node(receiver), *[dict_to_node(arg) for arg in args]],
                _mk_type(spec),
                _mk_span(span),
                "",
                "",
                -1,
            )
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Hash":
            return self._hash_method(node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Pattern":
            return self._pattern_method(node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Match":
            return self._match_method(node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Lock":
            return _lock_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") in {"Thread", "Event", "Condition", "Semaphore"}:
            return _thread_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Task" and thas(tacc(receiver, "type"), "elem"):
            # The asyncio task handle carries the element type of its frame
            # in the type record - the synthesis at the annotation and the
            # server paths always writes it. A user class that merely shares
            # the name carries no elem: without the discrimination its
            # done/result/cancel calls miscompiled onto the asyncio symbols,
            # and _task_method crashed indexing the absent key (issue #2505).
            return _task_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "AsyncEventLoop":
            return _loop_method(self, node, span, receiver)
        if (
            kind == "class"
            and tacc(tacc(receiver, "type"), "name") == "ConcurrentFuture"
            and thas(tacc(receiver, "type"), "elem")
        ):
            return _cfuture_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") in {
            "AsyncLock",
            "AsyncEvent",
            "AsyncSemaphore",
            "AsyncQueue",
            "AsyncTaskGroup",
        }:
            return _prim_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "AsyncProcess":
            return _proc_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") in {"Popen", "PopenText"}:
            return _popen_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") in {"PopenPipe", "PopenPipeText"}:
            return _pipe_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Queue":
            return _queue_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "ndarray":
            # The ndarray method surface (issue #496): the handler answers
            # the names in the subset and refuses the rest by name.
            called = _ndarray_method(self, node, span, receiver, node.func.attr)
            if called is not None:
                return called
            self.fail(
                node,
                "PS2001",
                f"pyscriptc_ndarray.{node.func.attr} is not in the lowered subset of pyscriptc_ndarray",
            )
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "DefaultSelector":
            return _selector_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Socket":
            return _socket_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "HTTPServer":
            return _httpserver_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "HttpServerHeaders":
            # `self.headers.get(name)`: the header's value (issue #1270).
            called = _http_headers_method(self, node, span, receiver)
            if called is not None:
                return called
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "HttpServerReader":
            # `self.rfile.read(n)`: the request's body bytes.
            called = _http_reader_method(self, node, span, receiver)
            if called is not None:
                return called
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "HttpServerWriter":
            # `self.wfile.write(data)`: the response's body bytes.
            called = _http_writer_method(self, node, span, receiver)
            if called is not None:
                return called
        if kind == "class" and self.is_http_handler_instance(tacc(tacc(receiver, "type"), "name")):
            # The http.server handler's own methods (issue #1270, slice 2):
            # `send_response`, `send_header` and `end_headers` write into
            # the response record the accept loop parked on the instance.
            called = _http_handler_method(self, node, span, receiver)
            if called is not None:
                return called
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "StreamReader":
            return _reader_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "StreamWriter":
            return _writer_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "Server":
            return _server_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") in {"TarFile", "ZipFile"}:
            return _archive_method(self, node, span, receiver)
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "EmailMessage":
            return _email_method(self, node, span, receiver)
        if (
            kind == "class"
            and tacc(tacc(receiver, "type"), "name") == "Logger"
            and node.func.attr in {"debug", "info", "warning", "error", "critical", "exception"}
            and len(node.args) > 1
        ):
            # CPython's level methods take `msg, *args` and %-format lazily,
            # only when the record emits. The compile formats eagerly at the
            # call site — `msg % (args...)` through the ordinary string-mod
            # lowering — which is output-identical in every emitted record;
            # the divergence is only visible when the formatting itself
            # raises or side-effects under a disabled level.
            fmt = ast.BinOp(
                left=node.args[0],
                op=ast.Mod(),
                right=ast.Tuple(elts=list(node.args[1:]), ctx=ast.Load()),
            )
            for sub in ast.walk(fmt):
                sub.lineno, sub.col_offset = node.lineno, node.col_offset
                sub.end_lineno, sub.end_col_offset = node.end_lineno, node.end_col_offset
            node = copy.copy(node)
            node.args = [fmt]
        if kind == "class" and tacc(tacc(receiver, "type"), "name") == "DateTime" and node.func.attr == "replace":
            # replace has no CLASS_METHODS row - its keywords are the lowering's
            # own shape (issue #1819) - so the spec probe cannot route it.
            return self._synth_call(node, span, receiver)
        if kind == "class" and synth_method(tacc(tacc(receiver, "type"), "name"), node.func.attr) is not None:
            return self._synth_call(node, span, receiver)
        if kind == "dict" and node.func.attr == "copy":
            # dict.copy() is the one-source splat: a fresh dict with every
            # entry applied, the shallow copy CPython spells. The receiver
            # appears once in the display exactly like the call evaluates it
            # once, so the rewrite keeps the evaluation count.
            if node.args or node.keywords:
                self.fail(node, "PS2003", "dict.copy expects 0 argument(s)")
            display = ast.copy_location(ast.Dict(keys=[None], values=[node.func.value]), node)
            ast.fix_missing_locations(display)
            return self._expr(display, expect)
        if kind == "dict" and node.func.attr == "keys":
            return self._dict_keys(node, span, receiver)
        if kind == "dict" and node.func.attr == "get" and len(node.args) in {1, 2} and not node.keywords:
            # `tget(d, k, default)` is `d[k] if k in d else default`. The 1-arg
            # form's `else None` arm unifies into the tagged `V | None`.
            # Issue #1368: a tuple key lowers under the dict's key type, so a
            # tuple display unifies with the annotated tuple shape.
            key_expect = (
                tacc(tacc(receiver, "type"), "key") if self._tuple_key_ok(tacc(tacc(receiver, "type"), "key")) else None
            )
            key = self._expr(node.args[0], key_expect)
            self._expect(node, tacc(key, "type"), tacc(tacc(receiver, "type"), "key"), "dict.get key")
            d_t = self._temp("getd").replace(".", "_")
            k_t = self._temp("getk").replace(".", "_")
            tset(self.locals, d_t, tacc(receiver, "type"))
            tset(self.locals, k_t, tacc(tacc(receiver, "type"), "key"))
            for t, v in ((d_t, receiver), (k_t, key)):
                self.prelude.append(_assign(t, v, span))
            ifexp = ast.IfExp(
                test=ast.Compare(
                    left=ast.Name(id=k_t, ctx=ast.Load()),
                    ops=[ast.In()],
                    comparators=[ast.Name(id=d_t, ctx=ast.Load())],
                ),
                body=ast.Subscript(
                    value=ast.Name(id=d_t, ctx=ast.Load()),
                    slice=ast.Name(id=k_t, ctx=ast.Load()),
                    ctx=ast.Load(),
                ),
                orelse=node.args[1] if len(node.args) == 2 else ast.Constant(value=None),
            )
            for sub in ast.walk(ifexp):
                sub.lineno, sub.col_offset = node.lineno, node.col_offset
                sub.end_lineno, sub.end_col_offset = node.end_lineno, node.end_col_offset
            if len(node.args) == 2:
                value = self._expr(ifexp, _get_expect(expect, tacc(tacc(receiver, "type"), "value")))
                self._expect(node, tacc(value, "type"), tacc(tacc(receiver, "type"), "value"), "dict.get default")
                return value
            if _type_kind(tacc(tacc(receiver, "type"), "value")) == "dynval":
                # Issue #1226: `None` is an arm of the dynamic value sum, so
                # the missing-key arm is the None cell and the read's type is
                # the sum itself, not `dynval | None`.
                return self._expr(ifexp, tacc(tacc(receiver, "type"), "value"))
            return self._expr(ifexp)
        if kind == "dict" and tget(tacc(receiver, "type"), "ordered") and node.func.attr in {"move_to_end", "popitem"}:
            self.fail(node, "PS2001", f"OrderedDict.{node.func.attr} is not lowered")
        if kind == "dict" and node.func.attr in {"values", "items", "pop", "setdefault", "update", "clear"}:
            attr = node.func.attr
            self._reject_keywords(node)
            dtyp = tacc(receiver, "type")
            key_t, val_t = tacc(dtyp, "key"), tacc(dtyp, "value")
            if attr in {"values", "items"}:
                if node.args:
                    self.fail(node, "PS2003", f"dict.{attr} expects 0 argument(s)")
                if tacc(key_t, "kind") not in {"int", "str"}:
                    self.fail(node, "PS2002", "dict keys are int or str")
                if attr == "values":
                    return self._abi_call(
                        "builtins", "dict.values", [receiver], {"kind": "list", "elem": val_t}, "ps_dict_values", span
                    )
                elem = self._tuple_type([key_t, val_t], node)
                return self._abi_call(
                    "builtins", "dict.items", [receiver], {"kind": "list", "elem": elem}, "ps_dict_items", span
                )
            if attr in {"update", "clear"}:
                # Both mutate the map in place; the abi call carries the receiver
                # pointer, so a name is not required.
                if attr == "clear":
                    if node.args:
                        self.fail(node, "PS2003", "dict.clear expects 0 argument(s)")
                    call = self._abi_call("builtins", "dict.clear", [receiver], {"kind": "none"}, "ps_map_clear", span)
                else:
                    if len(node.args) != 1:
                        self.fail(node, "PS2003", "dict.update expects 1 argument(s)")
                    other = self._expr(node.args[0])
                    if tacc(tacc(other, "type"), "kind") != "dict":
                        self.fail(node, "PS1003", "dict.update takes a dict")
                    self._expect(node, tacc(tacc(other, "type"), "key"), key_t, "dict.update key")
                    self._expect(node, tacc(tacc(other, "type"), "value"), val_t, "dict.update value")
                    # Counter.update adds counts; dict.update replaces them.
                    symbol = "ps_counter_update" if tget(dtyp, "counter") else "ps_map_update"
                    call = self._abi_call("builtins", "dict.update", [receiver, other], {"kind": "none"}, symbol, span)
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            # pop and setdefault are statements: the dict is bound to a temp,
            # the key checked with `in`, and the value bound before a ps_map_del
            # or a setitem. `del` shares the ps_map_del call.
            if attr == "setdefault" and len(node.args) != 2:
                self.fail(node, "PS2003", "dict.setdefault expects 2 argument(s)")
            if attr == "pop" and len(node.args) not in {1, 2}:
                self.fail(node, "PS2003", "dict.pop expects 1 or 2 argument(s)")
            d_t = self._temp("popd").replace(".", "_")
            k_t = self._temp("popk").replace(".", "_")
            key = self._expr(node.args[0])
            self._expect(node, tacc(key, "type"), key_t, f"dict.{attr} key")
            tset(self.locals, d_t, dtyp)
            tset(self.locals, k_t, key_t)
            for t, v in ((d_t, receiver), (k_t, key)):
                self.prelude.append(_assign(t, v, span))
            if attr == "setdefault":
                val = self._expr(node.args[1], val_t)
                self._expect(node, tacc(val, "type"), val_t, "dict.setdefault value")
                cond = _contains_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), True, span)
                put = _setitem_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), val, span)
                self.prelude.append(_if_node(cond, [put], [], span))
                return _subscript_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), val_t, span)
            v_t = self._temp("popv").replace(".", "_")
            tset(self.locals, v_t, val_t)
            getitem = _subscript_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), val_t, span)
            counted = _type_kind(key_t) in {"str", "bytes"} or _type_kind(val_t) in {"str", "bytes"}
            delitem = self._abi_call(
                "builtins",
                "dict.delitem",
                [_name(d_t, dtyp, span), _name(k_t, key_t, span)],
                {"kind": "none"},
                "ps_map_del_owning" if counted else "ps_map_del",
                span,
            )
            then = [_assign(v_t, getitem, span), _expr_node(delitem, span)]
            if len(node.args) == 2:
                fallback = self._expr(node.args[1], val_t)
                self._expect(node, tacc(fallback, "type"), val_t, "dict.pop default")
                other = [_assign(v_t, fallback, span)]
            else:
                other = [_raise_keyerror(span)]
            cond = _contains_node(_name(d_t, dtyp, span), _name(k_t, key_t, span), False, span)
            self.prelude.append(_if_node(cond, then, other, span))
            return _name(v_t, val_t, span)
        if kind == "class":
            return self._method_call(node, span, receiver)
        if kind == "iter":
            # The iterator shell carries no user-visible methods: iteration
            # goes through the `next()` builtin and `for`, so any attribute
            # call fences by name exactly like the synthetic cursor class's
            # method miss did before the retype.
            self.fail(node, "PS2001", f"{_show(tacc(receiver, 'type'))}.{node.func.attr} is not a method")
        self.fail(node, "PS2001", f"call of attribute is not lowered ({_dotted(node.func)})")
        raise AssertionError("unreachable")

    def _super_call(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        """`super().method(args)` and `super(C, self).method(args)`: resolution
        starts one MRO step past the start class — the class the enclosing
        method text lives in (CPython's __class__ cell) for the zero-arg
        form, the explicit first argument for the two-arg form. The receiver
        is still self, so the emitted symbol is the one valid for
        self's static layout — the same `_emit_owner` rule every call uses.

        `super().__init__` on an exception class lowers to the runtime's
        own `__init__` (the record's message), not a class method: the
        builtin base has no lowered body to dispatch to.
        """
        assert isinstance(node.func, ast.Attribute)
        super_call = node.func.value
        assert isinstance(super_call, ast.Call)
        class_name, _, method_name = (self.function or "").rpartition(".")
        info = self.classes.get(class_name)
        owner = tacc(info, "method_owner").get(method_name) if info is not None else None
        self_t = tget(tget(self.locals, "self", {}), "name") if owner is not None else None
        if owner is None or self_t is None:
            self.fail(node, "PS2002", "super is not lowered")
        mro = tget(self.classes[self_t], "mro", [self_t])
        if owner not in mro:
            self.fail(node, "PS2002", "super is not lowered")
        # Two-argument form `super(C, self)`: the resolution start is C in
        # self's MRO instead of the class the method text lives in. C must
        # sit in self's MRO; the receiver must be the `self` local.
        if super_call.args or super_call.keywords:
            if super_call.keywords or len(super_call.args) != 2:
                self.fail(super_call, "PS2002", "super() takes zero or two positional arguments")
            start = super_call.args[0]
            recv = super_call.args[1]
            if not isinstance(start, ast.Name) or not isinstance(recv, ast.Name):
                self.fail(super_call, "PS2002", "super(C, self) takes a class and the self local")
            if recv.id != "self" or start.id not in mro:
                self.fail(super_call, "PS2002", "super(C, self) needs a base of the receiver's class")
            owner = start.id
        method = node.func.attr
        ancestors = mro[mro.index(owner) + 1 :]
        # The exception path: an ancestor off the class table that is a
        # builtin exception (`Exception`, `ValueError`, ...). The builtin
        # base has no lowered body, so `super().__init__(msg)` is the
        # class's message: the raise site computes it (a raise does not
        # call `__init__`, divergence 9), and the call itself is a no-op
        # here. The message expression is only checked for shape here; the
        # raise site evaluates it.
        builtin_ancestor = next((name for name in ancestors if name in EXCEPTIONS), None)
        if method == "__init__" and builtin_ancestor is not None and builtin_ancestor not in self.classes:
            if tget(self.classes[self_t], "exception") is None:
                self.fail(node, "PS2001", f"{self_t}.__init__ is not a method")
            # The builtin base takes the message and nothing else. A super
            # call that lands on a user exception base keeps its own
            # arity: that base's `__init__` takes it.
            #
            # CPython's `Exception.__init__(*args)` takes any number of
            # arguments (they become `e.args`), so the one-scalar floor is
            # the lowering's, not the base's. A class that answers its own
            # `__str__` never shows the base message, so the extra
            # arguments lower as a no-op there: the raise site computes the
            # `__str__` result and the base message never surfaces
            # (iniconfig's ParseError shape). A class without the `__str__`
            # keeps the one-scalar floor: `str(e)` reads the base message,
            # and the runtime's one scalar slot cannot carry CPython's
            # tuple-of-args spelling.
            if len(ancestors) == 1 and len(node.args) > 1:
                info = self.classes.get(self_t)
                defines_str = info is not None and thas(tget(info, "methods", {}), "__str__")
                if not defines_str:
                    self.fail(node, "PS2003", "exception takes one scalar argument")
            return _const_none(span)
        ancestor = next(
            (name for name in ancestors if thas(tget(self.classes.get(name, {}), "methods", {}), method)), None
        )
        if ancestor is None:
            self.fail(node, "PS2001", f"{self_t}.{method} is not a method")
        sig = tacc(tacc(self.classes[ancestor], "methods"), method)
        if tacc(self.classes[ancestor], "method_kind").get(method, "method") != "method":
            self.fail(node, "PS2001", f"{self_t}.{method} is not a method")
        params = [param for param in sig[0] if tacc(param, "name") != "self"]
        args = [_name("self", tacc(self.locals, "self"), span), *self._fill_args(node, params, f"{self_t}.{method}")]
        emit = next(
            (
                name
                for name in ancestors
                if thas(tget(self.classes.get(name, {}), "methods", {}), method)
                and (name == ancestor or not thas(tget(self.classes[name], "chain", {name}), ancestor))
            ),
            ancestor,
        )
        return _function_call_node(f"cls.{emit}.{method}", args, sig[1], span)

    def _opt_env_get(self, node: ast.Call, key: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """`os.getenv(k)` / `os.environ.get(k)`: the tagged `str | None`.

        The cell starts untagged; only when ps_env_has reports the key is it
        filled with ps_os_getenv's str.
        """
        opt_t = self._opt_type({"kind": "str"}, node)
        res = self._opt_box(None, opt_t, span)
        dest = tacc(res, "id")
        has = self._abi_call("os", "environ.contains", [key], {"kind": "bool"}, "ps_env_has", span)
        got = self._abi_call("os", "environ.get", [key], {"kind": "str"}, "ps_os_getenv", span)
        self.prelude.append(_if_node(has, _opt_fill(dest, opt_t, got, span), [], span))
        return res

    def _named_class_call(self, node: ast.Call, span: dict[str, Any], class_name: str) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        info = self.classes[class_name]
        if tget(info, "enum"):
            self.fail(node, "PS2002", f"{class_name} is not callable")
        method = node.func.attr
        kind = tget(info, "method_kind", {}).get(method)
        sig = tacc(info, "methods").get(method)
        if kind == "property":
            self.fail(node, "PS2002", "a property is not called")
        if kind not in {"static", "class"} or sig is None:
            self.fail(node, "PS2002", f"{class_name}.{method} needs an instance")
        owner = tget(info, "method_owner", {}).get(method, class_name)
        args = self._fill_args(node, sig[0], f"{class_name}.{method}")
        if kind == "class":
            # The receiver class rides as the compile-time class id
            # (issue #447, divergence 10); the body's `cls` reads it.
            args = [_const_int(self._class_ids.of(class_name), span), *args]
        return _function_call_node(f"cls.{owner}.{method}", args, sig[1], span)

    def _method_call(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        class_name = tacc(tacc(receiver, "type"), "name")
        method = node.func.attr
        if tget(self.classes.get(class_name, {}), "aiter") and method in {"__aiter__", "__anext__"}:
            # The async iterator protocol on the synthetic cross-unit type:
            # both methods are the identity — the frame is its own iterator
            # and its own awaitable, exactly as on the concrete frame class.
            if node.args or node.keywords:
                self.fail(node, "PS2003", f"{method} takes no arguments")
            return receiver
        if tget(self.classes.get(class_name, {}), "agen") and method == "athrow":
            # The throw slot pins at field 3 on every async generator frame,
            # so the cross-unit injection is the same write the concrete
            # frame's method performs: the code lands on the frame and the
            # consumer's await drives the resume that raises it inside the
            # generator's own try outline.
            if node.keywords:
                self.fail(node, "PS2003", "keyword arguments are not lowered")
            if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
                self.fail(node, "PS2002", "athrow takes one exception class")
            throw_name = node.args[0].id
            if (
                throw_name not in EXCEPTIONS
                and throw_name not in RESERVED_EXCEPTIONS
                and not tget(self.classes.get(throw_name, {}), "exception")
            ):
                resolved = self.class_aliases.get(throw_name, throw_name)
                if not tget(self.classes.get(resolved, {}), "exception"):
                    self.fail(node.args[0], "PS2002", "athrow takes a lowered exception class")
                throw_name = resolved
            if throw_name in EXCEPTIONS:
                code = EXCEPTIONS[throw_name]
            elif throw_name in RESERVED_EXCEPTIONS:
                code = RESERVED_EXCEPTIONS[throw_name]
            else:
                code = int(tacc(self.classes[throw_name], "exc_code"))
            thrown = dict_to_node(_const_int(code, span))
            self.prelude.append(_ir.setattr_stmt(dict_to_node(receiver), THROW, thrown, _mk_span(span)))
            return receiver
        if tget(self.classes.get(class_name, {}), "agen") and method == "_ps_aclose":
            # The aclose desugar's throw arm on the synthetic type: the same
            # unconditional GeneratorExit store the concrete frame's method
            # performs — the swallow rules live in the desugar itself, which
            # is receiver-type-agnostic, so the whole contract crosses.
            if node.args or node.keywords:
                self.fail(node, "PS2003", "aclose takes no arguments")
            close_code = dict_to_node(_const_int(tacc(EXCEPTIONS, "GeneratorExit"), span))
            self.prelude.append(_ir.setattr_stmt(dict_to_node(receiver), THROW, close_code, _mk_span(span)))
            return receiver
        if tget(self.classes.get(class_name, {}), "agen") and method == "asend":
            # The send half of the synthetic cross-unit type: one pinned
            # field write plus the identity answer, exactly the body the
            # concrete frame class emits — the slot sits at the index the
            # synthetic layout declares, which the acceptance proof showed
            # is the frame's own layout. The value crosses in the
            # annotation's send type; the proof showed the frame's live
            # yield reads the same type.
            send_t = tget(self.classes[class_name], "send", {})
            if len(node.args) != 1 or node.keywords:
                self.fail(node, "PS2003", "asend takes one positional value")
            value = self._expr(node.args[0])
            if not types_equal(tacc(value, "type"), send_t):
                self.fail(node, "PS1003", f"asend takes {_show(send_t)}")
            self.prelude.append(_ir.setattr_stmt(dict_to_node(receiver), SEND, dict_to_node(value), _mk_span(span)))
            return receiver
        if class_name not in self.classes:
            self.fail(node, "PS2002", f"{class_name} did not lower")
        info = self.classes[class_name]
        if tget(info, "union"):
            return self._union_method_call(node, span, receiver, method, info)
        sig = tacc(info, "methods").get(method)
        contract_only = False
        if sig is None:
            sig = self._contract_method_sig(class_name, method)
            contract_only = sig is not None
        kind = tget(info, "method_kind", {}).get(method, "method")
        virtual_entries: list[tuple[str, str, str, tuple[list[dict[str, Any]], dict[str, Any]]]] = []
        virtual_mismatch: str | None = None
        if kind == "method" and sig is not None and method != "__init__":
            virtual_entries, virtual_mismatch = self._virtual_dispatch_entries(class_name, method, sig)
        if virtual_mismatch is not None:
            self.fail(
                node,
                "PS2001",
                f"{class_name}.{method} has a closed-world override on {virtual_mismatch} with a different signature",
            )
        if virtual_entries or (contract_only and kind == "method" and sig is not None):
            # An empty entry list under a declaration-only contract is dead
            # code in every valid program (no implementor exists to build
            # the receiver from), but the shape still must compile: the
            # contract-only fallback chain lowers it instead of emitting a
            # call to a body that does not exist.
            return self._virtual_method_call(
                node, span, receiver, class_name, method, sig, virtual_entries, contract_only
            )
        if tget(info, "protocol") and kind == "method" and self._concrete_protocol_impl(class_name, method) is not None:
            # A protocol member whose override shape the closed-world ladder
            # cannot carry stays fenced rather than statically misdispatched.
            self.fail(
                node,
                "PS2001",
                f"a Protocol-typed receiver dispatches statically; {class_name}.{method} "
                "has no virtual call on a concrete subclass (use the concrete type)",
            )
        if not tget(info, "protocol"):
            override = self._descendant_override(class_name, method)
            if override is not None:
                self.fail(
                    node,
                    "PS2001",
                    f"{class_name}.{method} dispatches statically but {override} overrides it; "
                    "a method call on an inherited receiver has no virtual call (use the concrete type)",
                )
        if sig is None or method == "__init__" or kind == "property":
            if kind == "property":
                self.fail(node, "PS2002", "a property is not called")
            if tget(info, "protocol") and self._concrete_protocol_impl(class_name, method) is not None:
                # Issue #801: declaration-only Protocol members skip class
                # lowering, so the receiver resolves to no body at all while a
                # concrete override exists. Fence instead of a bare "not a
                # method": the same dispatch gap.
                self.fail(
                    node,
                    "PS2001",
                    f"a Protocol-typed receiver dispatches statically; {class_name}.{method} "
                    "has no virtual call on a concrete subclass (use the concrete type)",
                )
            self.fail(node, "PS2001", f"{class_name}.{method} is not a method")
        if kind in {"static", "class"}:
            owner = tget(info, "method_owner", {}).get(method, class_name)
            args = self._fill_args(node, sig[0], f"{class_name}.{method}")
            if kind == "class":
                # The receiver class rides as the compile-time class id
                # (issue #447, divergence 10); the body's `cls` reads it.
                args = [_const_int(self._class_ids.of(class_name), span), *args]
        else:
            owner = self._emit_owner(class_name, method)
            params = [param for param in sig[0] if tacc(param, "name") != "self"]
            if node.args or node.keywords:
                # Explicit arguments can rebind a plain receiver name; pin
                # it before evaluating them. A zero-argument call cannot.
                receiver = self._pin_strict(receiver, self.prelude, span)
            filled = self._fill_args(node, params, f"{class_name}.{method}")
            if filled is None:
                # A generator frame crossed into an iterator-shaped
                # parameter: the frame-specialized method copy answers the
                # call (issue #441).
                return self._frame_method_call(node, span, class_name, owner, method, params, sig[1])
            args = [receiver, *filled]
        return _function_call_node(f"cls.{owner}.{method}", args, sig[1], span)

    def _contract_method_sig(self, class_name: str, method: str) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """The nearest declaration-only contract of `method` in `class_name`'s MRO.

        Contract rows deliberately do not join `methods`: they have no body
        to emit. Dispatch still resolves them through the same MRO as a
        concrete member, so an abstract declaration inherited through an
        intermediate abstract class remains callable when a concrete
        descendant implements it.
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        for ancestor in tget(info, "mro", [class_name]):
            ainfo = self.classes.get(ancestor)
            if ainfo is None:
                continue
            sig = tget(ainfo, "contract_methods", {}).get(method)
            if sig is not None:
                return sig
        return None

    def _virtual_dispatch_entries(
        self,
        class_name: str,
        method: str,
        sig: tuple[list[dict[str, Any]], dict[str, Any]],
        want_kind: str = "method",
    ) -> tuple[list[tuple[str, str, str, tuple[list[dict[str, Any]], dict[str, Any]]]], str | None]:
        """The concrete override table of one closed-world virtual call.

        Every entry is `(runtime class, emitted owner, effective owner,
        method signature)`. Exact layout ids are unique, so the emission
        order of the entries is semantically irrelevant. A descendant that
        still resolves to the static owner needs no row: the fallback call
        already answers the same body. An override whose signature drifts
        cannot share the monomorphic call shape, so the caller keeps the
        fence rather than selecting a body CPython would call with the
        wrong argument contract.
        """
        info = self.classes[class_name]
        static_owner = tget(info, "method_owner", {}).get(method, class_name)
        entries: list[tuple[str, str, str, tuple[list[dict[str, Any]], dict[str, Any]]]] = []
        mismatch: str | None = None
        scan_classes: dict[str, dict[str, Any]] = {}
        for export_name, export_info in getattr(self, "program_class_exports", {}).items():
            if isinstance(export_name, str) and isinstance(export_info, dict):
                scan_classes[export_name] = export_info
        for local_name, local_info in self.classes.items():
            scan_classes[local_name] = local_info

        def scan_chain(class_info: dict[str, Any]) -> set[str]:
            chain = tget(class_info, "chain", set())
            if isinstance(chain, list):
                return set(chain)
            if isinstance(chain, set):
                return chain
            return set()

        def scan_emit_owner(runtime_name: str, runtime_info: dict[str, Any]) -> str:
            owner_name = tget(runtime_info, "method_owner", {}).get(method, runtime_name)
            for ancestor in tget(runtime_info, "mro", [runtime_name]):
                ancestor_info = scan_classes.get(ancestor)
                if ancestor_info is None or not thas(tget(ancestor_info, "methods", {}), method):
                    continue
                if ancestor == owner_name or not thas(scan_chain(ancestor_info), owner_name):
                    return ancestor
            return owner_name

        for name, xinfo in scan_classes.items():
            if name == class_name or tget(xinfo, "union") or tget(xinfo, "synthetic"):
                continue
            if class_name not in tget(xinfo, "mro", [name]):
                if not tget(info, "protocol") or not self._structurally_satisfies_protocol(class_name, name):
                    continue
            xsig = tget(xinfo, "methods", {}).get(method)
            owner = tget(xinfo, "method_owner", {}).get(method)
            if tget(xinfo, "method_kind", {}).get(method, "method") != want_kind:
                # A kind-changing redefinition (a property over a method, a
                # staticmethod over either) is an override CPython observes:
                # the call shape diverges rather than falling back to the
                # base body, so the closed table cannot silently skip it.
                if xsig is not None and owner is not None and owner != static_owner:
                    mismatch = name
                continue
            if xsig is None or owner is None or owner == static_owner:
                continue
            if not self._same_method_shape(sig[0], xsig[0], sig[1], xsig[1]):
                # A synthesized dataclass equality narrows `other` to its own
                # class, so the child row is not a substitutable override of
                # the parent row. Treating it as one would pass a base-typed
                # argument to a body that reads child-only fields. The static
                # parent row keeps the historical approximation instead.
                if method in {"__eq__", "__ne__"} and tget(xinfo, "generated_eq"):
                    continue
                mismatch = name
                continue
            emit_owner = scan_emit_owner(name, xinfo)
            entries.append((name, emit_owner, owner, xsig))
        return entries, mismatch

    def _virtual_method_call(
        self,
        node: ast.Call,
        span: dict[str, Any],
        receiver: dict[str, Any],
        class_name: str,
        method: str,
        sig: tuple[list[dict[str, Any]], dict[str, Any]],
        entries: list[tuple[str, str, str, tuple[list[dict[str, Any]], dict[str, Any]]]],
        contract_only: bool = False,
    ) -> dict[str, Any]:
        """A closed-world virtual instance-method call from source syntax."""
        params = [param for param in sig[0] if tacc(param, "name") != "self"]
        # CPython evaluates the receiver before the arguments, even when the
        # receiver is a plain name a walrus argument later rebinds. Bind that
        # value before `_fill_args`; the dispatch chain then reads only the
        # pinned temporary.
        receiver = self._pin_strict(receiver, self.prelude, span)
        filled = self._fill_args(node, params, f"{class_name}.{method}")
        if filled is None:
            self.fail(node, "PS2001", f"{class_name}.{method} is not a method")
        args = [self._pin(arg, self.prelude, span) for arg in filled]
        return self._virtual_dispatch_prepared(
            span,
            receiver,
            class_name,
            method,
            sig,
            entries,
            args,
            contract_only,
            receiver_prepared=True,
        )

    def _virtual_dispatch_prepared(
        self,
        span: dict[str, Any],
        receiver: dict[str, Any],
        class_name: str,
        method: str,
        sig: tuple[list[dict[str, Any]], dict[str, Any]],
        entries: list[tuple[str, str, str, tuple[list[dict[str, Any]], dict[str, Any]]]],
        args: list[dict[str, Any]],
        contract_only: bool = False,
        receiver_prepared: bool = False,
    ) -> dict[str, Any]:
        """A closed-world virtual call whose arguments already lowered.

        The subset has no runtime method table and no monkeypatching, so the
        honest dispatch object is a type switch over the classes present in
        this program. The receiver is read once; each exact-layout arm calls
        the effective owner directly; the final arm is the statically
        resolved body. This is the second rung below an existential: no
        runtime class mutation can make the table incomplete.
        """
        if receiver_prepared:
            recv = receiver
        elif _maybe_node_kind(receiver) == "name":
            recv_name = self._temp("vrecv")
            tset(self.locals, recv_name, tacc(receiver, "type"))
            self.prelude.append(_assign(recv_name, receiver, span))
            recv = _name(recv_name, tacc(receiver, "type"), span)
        else:
            recv = self._pin(receiver, self.prelude, span)
        ret = sig[1]
        result: str | None = None
        if _type_kind(ret) != "none":
            result = self._temp("vdisp")
            tset(self.locals, result, ret)

        def call_stmt(
            owner: str,
            call_ret: dict[str, Any],
            self_type: dict[str, Any] | None = None,
        ) -> list[dict[str, Any]]:
            # The branch's exact-layout proof is the receiver refinement:
            # the slot keeps the base type, while the arm passes the same
            # pointer as the runtime class the proof just established.
            arg0 = recv if self_type is None else _name(tacc(recv, "id"), self_type, span)
            call = _function_call_node(f"cls.{owner}.{method}", [arg0, *args], call_ret, span)
            if result is None:
                return [_expr_node(call, span)]
            return [_assign(result, call, span)]

        if contract_only:
            # Every valid program shape is covered by the concrete rows. The
            # raise is the unreachable fallback of the erased Protocol/ABC
            # tier: it keeps an instantiated abstract shell from falling
            # through with an uninitialized result rather than pretending
            # the missing body exists.
            message = dict_to_node(_const_str(f"{class_name}.{method} has no concrete implementation", span))
            chain = [_ir.raise_stmt("AttributeError", _mk_span(span), -1, message)]
        else:
            static_owner = self._emit_owner(class_name, method)
            chain = call_stmt(static_owner, ret)
        for runtime_name, emit_owner, _owner, xsig in reversed(entries):
            test = self._abi_call(
                "builtins",
                "class.is",
                [recv],
                {"kind": "bool"},
                f"ps_obj_layout_is:{runtime_name}",
                span,
            )
            self_type = xsig[0][0]["type"] if xsig[0] and tacc(xsig[0][0], "name") == "self" else None
            chain = [_if_node(test, call_stmt(emit_owner, xsig[1], self_type), chain, span)]
        self.prelude.extend(chain)
        if result is None:
            return _const_none(span)
        return _name(result, ret, span)

    def _union_method_call(
        self,
        node: ast.Call,
        span: dict[str, Any],
        receiver: dict[str, Any],
        method: str,
        info: dict[str, Any],
    ) -> dict[str, Any]:
        """A common instance method on a closed union, dispatched on the union tag.

        The union cell already carries the exact arm index, so this is the
        closed-world protocol step: every arm must provide the same instance
        method shape, arguments evaluate once before the dispatch, and each
        tag arm calls that arm's concrete body directly. It is deliberately
        not an existential object: a missing member, a property/static/class
        method, or a signature drift keeps the fence rather than inventing a
        runtime lookup.
        """
        arms = tget(info, "arms") or []
        implementations: list[tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], str]] = []
        expected_params: list[dict[str, Any]] | None = None
        expected_ret: dict[str, Any] | None = None
        for arm in arms:
            arm_name = str(tget(arm, "name") or "")
            arm_info = self.classes.get(arm_name)
            sig = tget(arm_info or {}, "methods", {}).get(method)
            kind = tget(arm_info or {}, "method_kind", {}).get(method, "method")
            if sig is None or kind != "method" or method == "__init__":
                self.fail(
                    node,
                    "PS2001",
                    f"union method {method} needs the same instance method on every arm; "
                    f"{arm_name} does not provide it",
                )
            params = list(sig[0])
            ret = sig[1]
            if expected_params is None:
                expected_params = params
                expected_ret = ret
            elif not self._same_method_shape(expected_params, params, expected_ret, ret):
                self.fail(
                    node,
                    "PS2001",
                    f"union method {method} needs one signature across every arm; {arm_name} differs",
                )
            implementations.append((arm, params, ret, self._emit_owner(arm_name, method)))
        if not implementations or expected_params is None or expected_ret is None:
            self.fail(node, "PS2001", f"union method {method} is not a method")
        params = [param for param in expected_params if tacc(param, "name") != "self"]
        # The receiver is bound before argument lowering, even when it is a
        # plain name: CPython loads the receiver before the arguments, while
        # a walrus in an argument can rebind that same name. The dispatch
        # chain below reads the pinned temp, never the post-argument slot.
        if _maybe_node_kind(receiver) == "name":
            recv_name = self._temp("urecv")
            tset(self.locals, recv_name, tacc(receiver, "type"))
            self.prelude.append(_assign(recv_name, receiver, span))
            recv = _name(recv_name, tacc(receiver, "type"), span)
        else:
            recv = self._pin(receiver, self.prelude, span)
        filled = self._fill_args(node, params, f"union.{method}")
        if filled is None:
            self.fail(node, "PS2001", f"union method {method} is not a method")
        args = [self._pin(arg, self.prelude, span) for arg in filled]
        ret = expected_ret
        result: str | None = None
        if _type_kind(ret) != "none":
            result = self._temp("udisp")
            tset(self.locals, result, ret)
        chain: list[dict[str, Any]] = []
        for index in reversed(range(len(implementations))):
            arm, _params, arm_ret, owner = implementations[index]
            payload = _attr(recv, "_val", arm, span)
            call = _function_call_node(f"cls.{owner}.{method}", [payload, *args], arm_ret, span)
            if result is None:
                body = [_expr_node(call, span)]
            else:
                body = [_assign(result, call, span)]
            cond = _compare("==", _attr(recv, "_tag", {"kind": "int"}, span), _const_int(index, span), span)
            chain = [_if_node(cond, body, chain, span)]
        self.prelude.extend(chain)
        if result is None:
            return _const_none(span)
        return _name(result, ret, span)

    def _same_method_shape(
        self,
        left_params: list[dict[str, Any]],
        right_params: list[dict[str, Any]],
        left_ret: dict[str, Any],
        right_ret: dict[str, Any],
    ) -> bool:
        """Whether two instance method signatures carry the same closed-dispatch shape."""
        if not types_equal(left_ret, right_ret) or len(left_params) != len(right_params):
            return False
        for left, right in zip(left_params, right_params, strict=True):
            if tacc(left, "name") != tacc(right, "name"):
                return False
            if tacc(left, "name") != "self" and not types_equal(tacc(left, "type"), tacc(right, "type")):
                return False
            for mark in ("posonly", "kwonly", "vararg", "optdefault"):
                if bool(tget(left, mark)) != bool(tget(right, mark)):
                    return False
            left_default = tget(left, "default")
            right_default = tget(right, "default")
            if (left_default is None) != (right_default is None):
                return False
            if left_default is not None and self._default_shape(left_default) != self._default_shape(right_default):
                return False
        return True

    def _default_shape(self, value: Any) -> Any:
        """The semantic shape of a lowered constant default, without source spans."""
        if isinstance(value, dict):
            return tuple(
                (key, self._default_shape(item))
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
                if key != "span"
            )
        if isinstance(value, list):
            return tuple(self._default_shape(item) for item in value)
        if isinstance(value, (str, int, float, bool, type(None))):
            return value
        return repr(value)

    def _frame_method_call(
        self,
        node: ast.Call,
        span: dict[str, Any],
        class_name: str,
        owner: str,
        method: str,
        params: list[dict[str, Any]],
        ret: dict[str, Any],
    ) -> dict[str, Any]:
        """`obj.m(...)` whose frame argument crossed into an iterator-shaped
        parameter: lower to the method's frame-specialized copy.

        The copy is the method's own body with the parameter's type
        replaced by the frame; it emits beside the original method under
        the same `cls.{owner}.{method}.copy` shape the specialization
        queue drains. The receiver still rides slot 0, so the copied body
        sees `self` unchanged.
        """
        stmt = self.method_nodes.get((class_name, method))
        if stmt is None:
            self.fail(
                node,
                "PS2002",
                f"a generator frame as {class_name}.{method} argument is not lowered yet: "
                "the parameter keeps the cursor layout and the frame cannot cross the call "
                "boundary (bind it to a local)",
            )
        node.args = self._expand_starred(node)
        if node.keywords:
            self.fail(node, "PS2002", "keyword arguments on a frame-parameter call are not lowered")
        frame_slot: int | None = None
        frame_t: dict[str, Any] | None = None
        args: list[dict[str, Any]] = [self._expr(a) for a in node.args]
        for index, value in enumerate(args):
            if (
                frame_slot is None
                and index < len(params)
                and self._needs_frame_copy(tacc(params[index], "type"), tacc(value, "type"))
            ):
                frame_slot, frame_t = index, tacc(value, "type")
        if frame_slot is None or frame_t is None:
            self.fail(node, "PS2002", f"a generator frame as {class_name}.{method} argument is not lowered")
        emit_key = (class_name, method, frame_slot, type_key(frame_t))
        emit = self.frame_method_fns.get(emit_key)
        if emit is None:
            emit = f"{method}.{_type_slug(frame_t)}"
            tset(self.frame_method_fns, emit_key, emit)
            self.frame_method_queue.append((class_name, owner, method, emit, stmt, frame_slot, copy.deepcopy(frame_t)))
        receiver = self._expr(node.func.value) if isinstance(node.func, ast.Attribute) else None
        if receiver is None:
            self.fail(node, "PS2002", "the receiver did not lower")
        return _function_call_node(f"cls.{owner}.{emit}", [receiver, *args], ret, span)

    def _concrete_protocol_impl(self, protocol_name: str, method: str) -> str | None:
        """A subclass of `protocol_name` that owns its own `method` body.

        Protocol-typed method calls dispatch statically (issue #801): they
        always emit `cls.{protocol}.{method}`, so a concrete override on the
        value's real class never runs. This probe tells the fence whether the
        misdispatch is reachable.
        """
        for name, info in self.classes.items():
            if name == protocol_name or tget(info, "protocol"):
                continue
            if tget(info, "method_owner", {}).get(method) == name and self._is_subclass_name(name, protocol_name):
                return name
        return None

    def _descendant_override(self, class_name: str, method: str) -> str | None:
        """A strict descendant of `class_name` whose own body defines `method`, or None.

        The scan is the whole-program class table: `chain` carries a class's
        ancestors, and `method_owner` names the class a method body belongs
        to, so an override is a descendant whose owner for the method is
        itself. Dunders excepted by the caller, not here.
        """
        for name, info in self.classes.items():
            if name == class_name or tget(info, "protocol"):
                continue
            if not thas(tget(info, "chain", {name}), class_name):
                continue
            if thas(tget(info, "methods", {}), method) and tget(info, "method_owner", {}).get(method) == name:
                return name
        return None

    def _synth_call(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        class_name = tacc(tacc(receiver, "type"), "name")
        if class_name == "Path" and node.func.attr == "read_text" and node.keywords:
            return self._path_read_text(node, span, receiver)
        if class_name == "Path" and node.func.attr == "write_text" and node.keywords:
            return self._path_write_text(node, span, receiver)
        if class_name == "Path" and node.func.attr == "unlink" and node.keywords:
            return self._path_unlink(node, span, receiver)
        if class_name == "Path" and node.func.attr == "open":
            return self._path_open(node, span, receiver)
        if class_name == "Path" and node.func.attr in {"iterdir", "glob", "rglob"}:
            return self._path_scan(node, span, receiver)
        if class_name == "Path" and node.func.attr == "mkdir":
            return self._path_mkdir(node, span, receiver)
        if class_name == "DateTime" and node.func.attr == "replace":
            return self._dt_replace(node, span, receiver)
        if class_name in {"TextIO", "BytesIO"} and node.func.attr == "read":
            return self._io_read(node, span, receiver)
        self._reject_keywords(node)
        spec = synth_method(class_name, node.func.attr)
        if spec is None:
            self.fail(node, "PS2001", f"{class_name}.{node.func.attr} is not lowered")
        params = tacc(spec, "params")
        if len(node.args) != len(params):
            self.fail(node, "PS2003", f"{class_name}.{node.func.attr} expects {len(params)} argument(s)")
        args = [receiver]
        ret = tacc(spec, "return")
        if ret == "elem":
            ret = tacc(tacc(receiver, "type"), "elem")
        for arg_node, want in zip(node.args, params, strict=True):
            arg = self._expr(arg_node)
            expected = tacc(tacc(receiver, "type"), "elem") if want == "elem" else want
            if not types_equal(tacc(arg, "type"), expected):
                self.fail(node, "PS1003", f"{class_name}.{node.func.attr} argument has the wrong type")
            args.append(arg)
        module = _synth_module(class_name)
        return self._abi_call(module, f"{class_name}.{node.func.attr}", args, ret, tacc(spec, "symbol"), span)

    def _io_read(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`fh.read()` and `fh.read(n)`: the whole stream or a bounded read.

        CPython's `read` takes no keyword argument, so the size is a
        positional int. The zero-argument form keeps the `ps_io_read` row;
        the sized form lowers onto `ps_io_read_n`, which reads at most `n`
        items (code points on a text handle, bytes on a binary one), stops
        short at EOF and leaves the position where the read ended.
        """
        self._reject_keywords(node)
        if len(node.args) > 1:
            self.fail(node, "PS2003", "read expects 0 or 1 argument(s)")
        class_name = tacc(tacc(receiver, "type"), "name")
        spec = synth_method(class_name, "read")
        if spec is None:
            self.fail(node, "PS2001", f"{class_name}.read is not lowered")
        ret = tacc(spec, "return")
        if not node.args:
            return self._abi_call("io", f"{class_name}.read", [receiver], ret, tacc(spec, "symbol"), span)
        size = self._expr(node.args[0])
        if _type_kind(tacc(size, "type")) != "int":
            self.fail(node, "PS1003", "read size is an int")
        return self._abi_call("io", f"{class_name}.read_n", [receiver, size], ret, "ps_io_read_n", span)

    def _path_open(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`Path.open(mode, encoding=..., errors=..., newline=...)` is the
        builtin open over the path the object carries. The mode word, codec
        nibble and error bits are the same encoding the builtins open row
        uses (restlower/_io.py); the runtime entries delegate to ps_io_open.
        """
        # The mode table and codec shifts mirror restlower/_io.py exactly;
        # they encode the runtime's open-mode word, a stable ABI fact.
        open_modes = {"r": 1, "w": 2, "rb": 3, "wb": 4, "a": 5, "ab": 6}
        enc_shift = 4
        err_shift = 8
        open_errors = {"strict": 0, "replace": 1, "ignore": 2}
        codecs = {"utf-8": 0, "utf8": 0, "ascii": 1, "latin-1": 2, "latin1": 2}
        if len(node.args) > 1:
            self.fail(node, "PS2003", "Path.open expects 0 or 1 positional argument(s)")
        if any(kw.arg is None for kw in node.keywords):
            self.fail(node, "PS2002", "**kwargs are not lowered")
        mode_node: ast.expr | None = node.args[0] if node.args else None
        codec = 0
        errors = 0
        encoding_seen = False
        errors_seen = False
        codec_expr: ast.expr | None = None
        for kw in node.keywords:
            if kw.arg == "encoding":
                encoding_seen = True
                found = codecs.get(kw.value.value) if isinstance(kw.value, ast.Constant) else None
                if found is None:
                    if not isinstance(kw.value, ast.Name):
                        self.fail(kw, "PS2001", "Path.open encoding= is utf-8, ascii, or latin-1")
                    codec_expr = kw.value
                else:
                    codec = found
            elif kw.arg == "errors":
                errors_seen = True
                if not isinstance(kw.value, ast.Constant) or not isinstance(kw.value.value, str):
                    self.fail(kw, "PS2001", "Path.open errors= takes a strict, replace, or ignore string literal")
                found_errors = open_errors.get(kw.value.value.lower())
                if found_errors is None:
                    self.fail(kw, "PS2001", "Path.open errors= is strict, replace, or ignore")
                errors = found_errors
            elif kw.arg == "newline":
                if not isinstance(kw.value, ast.Constant) or kw.value.value not in {"", "\n", None}:
                    self.fail(kw, "PS2001", "Path.open newline= is the empty string; translation is not lowered")
            elif kw.arg == "mode":
                if mode_node is not None:
                    self.fail(kw, "PS2003", "mode given more than once")
                mode_node = kw.value
            else:
                self.fail(node, "PS2003", f"Path.open keyword {kw.arg} is not lowered")
        mode = "r"
        if mode_node is not None:
            if not isinstance(mode_node, ast.Constant) or not isinstance(mode_node.value, str):
                self.fail(node, "PS2001", "Path.open mode must be a string literal")
            mode = mode_node.value
        if mode not in open_modes:
            self.fail(node, "PS2001", "Path.open mode is not lowered")
        cls = "BytesIO" if thas(mode, "b") else "TextIO"
        if encoding_seen and thas(mode, "b"):
            self.fail(node, "PS2001", "binary mode doesn't take an encoding argument")
        if errors_seen and thas(mode, "b"):
            self.fail(node, "PS2001", "binary mode doesn't take an errors argument")
        if codec_expr is not None:
            name = self._expr(codec_expr)
            if type_key(tacc(name, "type")) != "str" and tget(tacc(name, "type"), "kind") != "str":
                self.fail(codec_expr, "PS2001", "Path.open encoding= is utf-8, ascii, or latin-1")
            codec_value = self._abi_call("io", "codec", [name], {"kind": "int"}, "ps_io_codec", span)
            code = _const_int(open_modes[mode], span)
            err_value = _const_int(errors, span)
            ret = {"kind": "class", "name": cls}
            args = [receiver, code, codec_value, err_value]
            return self._abi_call("pathlib", "Path.open", args, ret, "ps_path_open_enc", span)
        code = _const_int(open_modes[mode] | (codec << enc_shift) | (errors << err_shift), span)
        ret = {"kind": "class", "name": cls}
        return self._abi_call("pathlib", "Path.open", [receiver, code], ret, "ps_path_open", span)

    def _path_read_text(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        if node.args:
            self.fail(node, "PS2003", "Path.read_text expects 0 argument(s)")
        if len(node.keywords) != 1 or node.keywords[0].arg != "encoding":
            self.fail(node, "PS2003", "Path.read_text accepts only encoding")
        encoding = node.keywords[0].value
        allowed = {"utf-8", "utf8", "ascii", "latin-1", "latin1"}
        if not isinstance(encoding, ast.Constant) or encoding.value not in allowed:
            self.fail(node, "PS2001", "Path.read_text encoding is utf-8, ascii, or latin-1")
        spec = synth_method("Path", "read_text")
        if spec is None:
            self.fail(node, "PS2001", "Path.read_text is not lowered")
        return self._abi_call("pathlib", "Path.read_text", [receiver], {"kind": "str"}, tacc(spec, "symbol"), span)

    def _path_write_text(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`Path.write_text(text, encoding=...)` - the keyword accepts exactly
        the utf-8 spellings, where it is the no-op the subset's only encoding
        makes it. ascii and latin-1 stay fenced on purpose: CPython would
        raise on a character outside the codec where the native write is the
        utf-8 bytes regardless, so accepting them would diverge on exactly
        the input the encoding names.
        """
        if len(node.args) != 1:
            self.fail(node, "PS2003", "Path.write_text expects 1 argument(s)")
        if len(node.keywords) != 1 or node.keywords[0].arg != "encoding":
            self.fail(node, "PS2003", "Path.write_text accepts only encoding")
        encoding = node.keywords[0].value
        if not isinstance(encoding, ast.Constant) or encoding.value not in {"utf-8", "utf8"}:
            self.fail(node, "PS2001", "Path.write_text encoding is utf-8")
        spec = synth_method("Path", "write_text")
        if spec is None:
            self.fail(node, "PS2001", "Path.write_text is not lowered")
        arg = self._expr(node.args[0])
        if tacc(tacc(arg, "type"), "kind") != "str":
            self.fail(node, "PS1003", "Path.write_text argument has the wrong type")
        return self._abi_call(
            "pathlib", "Path.write_text", [receiver, arg], {"kind": "int"}, tacc(spec, "symbol"), span
        )

    def _list_sort_key(
        self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any], key_node: ast.expr
    ) -> dict[str, Any]:
        """`xs.sort(key=...)` sorts in place where `sorted` copies: the key
        machinery produces the ordered copy, and the copyback loop writes it
        into the receiver element by element, so every alias of the list
        observes the mutation exactly like CPython. The receiver evaluates
        once ahead of both reads.
        """
        pin = self._temp("sortrcv").replace(".", "_")
        tset(self.locals, pin, tacc(receiver, "type"))
        self.prelude.append(_ir.assign(pin, dict_to_node(receiver), _mk_span(span)))
        pinned_ref = ast.Name(id=pin, ctx=ast.Load())
        keywords = [ast.keyword(arg="key", value=key_node)]
        for kw in node.keywords:
            if kw.arg == "reverse":
                keywords.append(ast.keyword(arg="reverse", value=kw.value))
        sorted_call = ast.copy_location(
            ast.Call(func=ast.Name(id="sorted", ctx=ast.Load()), args=[pinned_ref], keywords=keywords), node
        )
        ast.fix_missing_locations(sorted_call)
        ordered = self._expr(sorted_call)
        otmp = self._temp("sortout").replace(".", "_")
        tset(self.locals, otmp, tacc(ordered, "type"))
        self.prelude.append(_ir.assign(otmp, dict_to_node(ordered), _mk_span(span)))
        i = self._temp("sorti").replace(".", "_")
        tset(self.locals, i, {"kind": "int"})
        lines = [
            f"{i} = 0",
            f"while {i} < len({pin}):",
            f"    {pin}[{i}] = {otmp}[{i}]",
            f"    {i} = {i} + 1",
        ]
        for stmt in ast.parse("\n".join(lines)).body:
            for sub in ast.walk(stmt):
                sub.lineno, sub.col_offset = node.lineno, node.col_offset
                sub.end_lineno, sub.end_col_offset = node.end_lineno, node.end_col_offset
            self.prelude.extend(self._body([stmt]))
        return _const_none(span)

    def _path_unlink(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`Path.unlink(missing_ok=True)` suppresses exactly the missing file:
        the errno-mapped exception still answers FileNotFoundError everywhere
        else, and every other failure raises either way.
        """
        if node.args:
            self.fail(node, "PS2003", "Path.unlink expects 0 argument(s)")
        if len(node.keywords) != 1 or node.keywords[0].arg != "missing_ok":
            self.fail(node, "PS2003", "Path.unlink accepts only missing_ok")
        flag = node.keywords[0].value
        if not isinstance(flag, ast.Constant) or not isinstance(flag.value, bool):
            self.fail(node, "PS2001", "Path.unlink missing_ok is a bool constant")
        if not flag.value:
            spec = synth_method("Path", "unlink")
            if spec is None:
                self.fail(node, "PS2001", "Path.unlink is not lowered")
            return self._abi_call("pathlib", "Path.unlink", [receiver], {"kind": "none"}, tacc(spec, "symbol"), span)
        return self._abi_call(
            "pathlib", "Path.unlink", [receiver, _const_int(1, span)], {"kind": "none"}, "ps_path_unlink_missing", span
        )

    def _path_scan(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`Path.iterdir()` / `Path.glob(pat)` are R24 iterator values: the
        runtime materializes a list[Path] and `_mk_iter` wraps it in the
        {seq, idx} cursor record `for`/`next`/`list` already lower."""
        assert isinstance(node.func, ast.Attribute)
        list_t = {"kind": "list", "elem": {"kind": "class", "name": "Path"}}
        self._reject_keywords(node)
        if node.func.attr == "iterdir":
            if node.args:
                self.fail(node, "PS2003", "Path.iterdir expects 0 argument(s)")
            seq = self._abi_call("pathlib", "Path.iterdir", [receiver], list_t, "ps_path_iterdir", span)
        else:
            if len(node.args) != 1:
                self.fail(node, "PS2003", f"Path.{node.func.attr} expects 1 argument(s)")
            pat_node = node.args[0]
            if node.func.attr == "rglob":
                # CPython 3.13 spells rglob(pat) as glob("**" / pat): the
                # recursive component simply prefixes the pattern.
                pat_node = ast.BinOp(left=ast.Constant(value="**/"), op=ast.Add(), right=pat_node)
                for sub in ast.walk(pat_node):
                    sub.lineno, sub.col_offset = node.lineno, node.col_offset
                    sub.end_lineno, sub.end_col_offset = node.end_lineno, node.end_col_offset
            pat = self._expr(pat_node)
            if tacc(tacc(pat, "type"), "kind") != "str":
                self.fail(node, "PS1003", f"Path.{node.func.attr} pattern is str")
            seq = self._abi_call("pathlib", f"Path.{node.func.attr}", [receiver, pat], list_t, "ps_path_glob", span)
        return _mk_iter(self, seq, node, span)

    def _dt_replace(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`datetime.replace(**overrides)` (issue #1819).

        Every field keyword rides one ABI row with -1 for the fields the
        call does not override; the tzinfo keyword picks the symbol: absent
        keeps the awareness, None strips it, a timezone object sets its
        fixed offset.
        """
        if node.args:
            self.fail(node, "PS2002", "datetime.replace takes keyword arguments")
        names = ["year", "month", "day", "hour", "minute", "second", "microsecond", "tzinfo"]
        slots = self._place_nodes(node, names)
        args = [receiver]
        for slot in slots[:7]:
            if slot is None:
                args.append(_const_int(-1, span))
                continue
            value = self._expr(slot)
            if tacc(tacc(value, "type"), "kind") != "int":
                self.fail(node, "PS1003", "datetime.replace fields are int")
            args.append(value)
        tzinfo = slots[7]
        ret = dict(tacc(receiver, "type"))
        if tzinfo is None:
            return self._abi_call("datetime", "datetime.replace", args, ret, "ps_dt_replace", span)
        if isinstance(tzinfo, ast.Constant) and tzinfo.value is None:
            return self._abi_call("datetime", "datetime.replace", args, ret, "ps_dt_replace_strip", span)
        tz = self._expr(tzinfo)
        if tget(tacc(tz, "type"), "kind") != "class" or tget(tacc(tz, "type"), "name") != "TimeZone":
            self.fail(node, "PS1003", "datetime.replace tzinfo is a timezone or None")
        args.append(tz)
        return self._abi_call("datetime", "datetime.replace", args, ret, "ps_dt_replace_tz", span)

    def _path_mkdir(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`Path.mkdir(mode=0o777, parents=False, exist_ok=False)` ->
        ps_path_mkdir. `parents`/`exist_ok` are bool literals; `mode` is any
        int expression."""
        slots = self._place_nodes(node, ["mode", "parents", "exist_ok"])
        mode = _const_int(0o777, span) if slots[0] is None else self._expr(slots[0])
        if tacc(tacc(mode, "type"), "kind") != "int":
            self.fail(node, "PS1003", "Path.mkdir mode is int")
        args = [receiver, mode]
        for slot, arg_name in zip(slots[1:], ("parents", "exist_ok"), strict=True):
            if slot is None:
                flag = _const_int(0, span)
            elif isinstance(slot, ast.Constant) and isinstance(slot.value, bool):
                flag = _const_int(1 if slot.value else 0, span)
            else:
                self.fail(node, "PS1003", f"Path.mkdir {arg_name} is a bool literal")
            args.append(flag)
        return self._abi_call("pathlib", "Path.mkdir", args, {"kind": "none"}, "ps_path_mkdir", span)

    def _path_context(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        if node.func.attr == "__enter__":
            if node.args or node.keywords:
                self.fail(node, "PS2003", "Path.__enter__ expects 0 argument(s)")
            return receiver
        if len(node.args) != 3 or node.keywords:
            self.fail(node, "PS2003", "Path.__exit__ expects 3 argument(s)")
        for arg in node.args:
            self._expr(arg)
        return _const_none(span)

    def _gen_throw(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`gen.throw(E)`: resume the frame with E's code pending (G2b, #438).

        The exception class is a name here (exception classes are not
        values in this subset). The call site resolves E to its code —
        builtin, reserved (GeneratorExit and friends, issue #162) or user —
        and the frame's own `throw` method does the rest: the resume
        re-enters at the live suspension point and raises the code inside
        the `try` outline the yield sits under, so the generator's own
        `except` handler sees it. A handler that catches it and yields
        again makes this call return that value; a code no handler matches
        propagates out of the call site, CPython's semantics.
        """
        if node.keywords:
            self.fail(node, "PS2003", "keyword arguments are not lowered")
        if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
            self.fail(node, "PS2002", "generator.throw takes one exception class")
        name = node.args[0].id
        if (
            name not in EXCEPTIONS
            and name not in RESERVED_EXCEPTIONS
            and not tget(self.classes.get(name, {}), "exception")
        ):
            resolved = self.class_aliases.get(name, name)
            if not tget(self.classes.get(resolved, {}), "exception"):
                self.fail(node.args[0], "PS2002", "generator.throw takes a lowered exception class")
            name = resolved
        frame_t = tacc(receiver, "type")
        frame_info = self.classes.get(str(tget(frame_t, "name")), {})
        elem = tget(frame_info, "coro_elem") or {"kind": "none"}
        if name in EXCEPTIONS:
            code = EXCEPTIONS[name]
        elif name in RESERVED_EXCEPTIONS:
            code = RESERVED_EXCEPTIONS[name]
        else:
            code = int(tacc(self.classes[name], "exc_code"))
        return _function_call_node(
            f"cls.{tacc(frame_t, 'name')}.throw",
            [receiver, _const_int(code, span)],
            elem,
            span,
        )

    def _agen_athrow(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`agen.athrow(E)`: the frame answers itself with the code pending.

        Unlike the sync throw, nothing resumes here: the method only stores
        E's code on the frame and returns it, and the consumer's `await`
        drives the resume — the injection at the live suspension point
        raises the code inside the generator's own `try` outline, so a
        handler that catches it and yields again makes the await produce
        that value, exactly CPython's semantics. A throw delivered to a
        never-started or finished frame raises out of the resume without
        entering the body (the prologue edge check).
        """
        if node.keywords:
            self.fail(node, "PS2003", "keyword arguments are not lowered")
        if len(node.args) != 1 or not isinstance(node.args[0], ast.Name):
            self.fail(node, "PS2002", "athrow takes one exception class")
        name = node.args[0].id
        if (
            name not in EXCEPTIONS
            and name not in RESERVED_EXCEPTIONS
            and not tget(self.classes.get(name, {}), "exception")
        ):
            resolved = self.class_aliases.get(name, name)
            if not tget(self.classes.get(resolved, {}), "exception"):
                self.fail(node.args[0], "PS2002", "athrow takes a lowered exception class")
            name = resolved
        if name in EXCEPTIONS:
            code = EXCEPTIONS[name]
        elif name in RESERVED_EXCEPTIONS:
            code = RESERVED_EXCEPTIONS[name]
        else:
            code = int(tacc(self.classes[name], "exc_code"))
        frame_t = tacc(receiver, "type")
        return _function_call_node(
            f"cls.{tacc(frame_t, 'name')}.athrow",
            [receiver, _const_int(code, span)],
            frame_t,
            span,
        )

    def _gen_close(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`gen.close()`: the frame's own `close` method (G2b, #438).

        CPython's close is `throw(GeneratorExit)` with two rules: the
        generator's `finally` runs, and an uncaught GeneratorExit is
        swallowed. The frame's `close` method does both, so the call site
        only dispatches.
        """
        if node.keywords:
            self.fail(node, "PS2003", "keyword arguments are not lowered")
        if node.args:
            self.fail(node, "PS2003", "generator.close takes 0 argument(s)")
        frame_t = tacc(receiver, "type")
        return _function_call_node(
            f"cls.{tacc(frame_t, 'name')}.close",
            [receiver],
            {"kind": "none"},
            span,
        )

    def _hash_method(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        """`h.update(data)`, `h.digest()` and `h.hexdigest()`.

        The hash object is the runtime record the hashlib constructors hand
        back (issue #1248): `update` folds bytes into the context and
        `digest`/`hexdigest` read the finalized digest out of it.
        """
        return _hashlib_method(self, node, span, receiver)

    def _pattern_method(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        self._reject_keywords(node)
        name = node.func.attr
        pattern = _attr(receiver, "pattern", {"kind": "str"}, span)
        flags = _attr(receiver, "flags", {"kind": "int"}, span)
        if name == "findall":
            if len(node.args) != 1:
                self.fail(node, "PS2003", "Pattern.findall expects 1 argument(s)")
            ret, symbol = self._group_tuple(node, node.func.value)
            text = self._expr(node.args[0])
            if tacc(tacc(text, "type"), "kind") != "str":
                self.fail(node, "PS1003", "Pattern.findall argument is " + _show(tacc(text, "type")) + ", expected str")
            expr = _mod_call("re", "findall", [pattern, text, flags], ret, span)
            if symbol:
                tset(expr, "symbol", symbol)
            return expr
        if name in {"search", "match", "fullmatch"}:
            if len(node.args) != 1:
                self.fail(node, "PS2003", f"Pattern.{name} expects 1 argument(s)")
            text = self._expr(node.args[0])
            if tacc(tacc(text, "type"), "kind") != "str":
                self.fail(node, "PS1003", f"Pattern.{name} argument is " + _show(tacc(text, "type")) + ", expected str")
            return self._re_opt_match(node, span, name, [pattern, text, flags])
        if name == "finditer":
            if len(node.args) != 1:
                self.fail(node, "PS2003", "Pattern.finditer expects 1 argument(s)")
            text = self._expr(node.args[0])
            if tacc(tacc(text, "type"), "kind") != "str":
                self.fail(
                    node, "PS1003", "Pattern.finditer argument is " + _show(tacc(text, "type")) + ", expected str"
                )
            return self._re_finditer(node, span, [pattern, text, flags])
        if name in {"sub", "subn"}:
            if len(node.args) not in {2, 3}:
                self.fail(node, "PS2003", f"Pattern.{name} expects 2-3 argument(s)")
            repl = self._expr(node.args[0])
            text = self._expr(node.args[1])
            if tacc(tacc(repl, "type"), "kind") != "str" or tacc(tacc(text, "type"), "kind") != "str":
                self.fail(node, "PS1003", f"Pattern.{name} arguments are str")
            count = self._expr(node.args[2]) if len(node.args) == 3 else _const_int(0, span)
            if tacc(tacc(count, "type"), "kind") != "int":
                self.fail(node, "PS1003", f"Pattern.{name} count is an int")
            if name == "subn":
                return self._re_subn(node, span, [pattern, repl, text, count, flags])
            return _mod_call("re", "sub", [pattern, repl, text, count, flags], {"kind": "str"}, span)
        if name == "split":
            if len(node.args) not in {1, 2}:
                self.fail(node, "PS2003", "Pattern.split expects 1-2 argument(s)")
            text = self._expr(node.args[0])
            if tacc(tacc(text, "type"), "kind") != "str":
                self.fail(node, "PS1003", "Pattern.split argument is " + _show(tacc(text, "type")) + ", expected str")
            maxsplit = self._expr(node.args[1]) if len(node.args) == 2 else _const_int(0, span)
            if tacc(tacc(maxsplit, "type"), "kind") != "int":
                self.fail(node, "PS1003", "Pattern.split maxsplit is an int")
            return _mod_call(
                "re", "split", [pattern, text, maxsplit, flags], {"kind": "list", "elem": {"kind": "str"}}, span
            )
        self.fail(node, "PS2001", f"Pattern.{name} is not lowered")
        raise AssertionError("unreachable")

    def _match_method(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        self._reject_keywords(node)
        name = node.func.attr
        if name not in {"group", "start", "end", "span"}:
            self.fail(node, "PS2001", f"Match.{name} is not lowered")
        if len(node.args) > 1:
            self.fail(node, "PS2003", f"Match.{name} expects 0-1 argument(s)")
        if node.args:
            index = self._expr(node.args[0])
            if tacc(tacc(index, "type"), "kind") != "int":
                self.fail(node, "PS2001", f"Match.{name} names are not lowered")
        else:
            index = _const_int(0, span)
        if name == "start" or name == "end":
            return self._abi_call("re", f"Match.{name}", [receiver, index], {"kind": "int"}, f"ps_match_{name}", span)
        if name == "span":
            start = self._abi_call("re", "Match.start", [receiver, index], {"kind": "int"}, "ps_match_start", span)
            end = self._abi_call("re", "Match.end", [receiver, index], {"kind": "int"}, "ps_match_end", span)
            return self._materialize_tuple([start, end], span, node)
        const0 = not node.args or (isinstance(node.args[0], ast.Constant) and node.args[0].value == 0)
        if const0:
            # Group 0 always takes part in a match that exists.
            return self._abi_call("re", "Match.group", [receiver, index], {"kind": "str"}, "ps_match_group", span)
        # `m.group(i)` is `str | None`: the group may not have taken part. Same
        # hit-then-fill optional as os.getenv.
        opt_t = self._opt_type({"kind": "str"}, node)
        res = self._opt_box(None, opt_t, span)
        dest = tacc(res, "id")
        hit = self._abi_call("re", "Match.group_hit", [receiver, index], {"kind": "bool"}, "ps_match_group_hit", span)
        got = self._abi_call("re", "Match.group", [receiver, index], {"kind": "str"}, "ps_match_group", span)
        self.prelude.append(_if_node(hit, _opt_fill(dest, opt_t, got, span), [], span))
        return res

    def _list_method(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        if self._receiver_is_frozen(node, receiver):
            self.fail(node, "PS2002", "frozenset has no mutating methods")
        attr = node.func.attr
        if attr == "append":
            self._reject_keywords(node)
            if len(node.args) != 1:
                self.fail(node, "PS2003", "list.append expects 1 argument(s)")
            # A receiver of any shape evaluates once and the read hands back
            # the object's own sequence pointer: the push mutates the same
            # sequence the container holds, the way CPython mutates the object
            # the read produced. `hits[k].append(x)` is the deslop.py shape.
            elem = tacc(tacc(receiver, "type"), "elem")
            receiver = self._pin_strict(receiver, self.prelude, span)
            value = self._expr(node.args[0], elem)
            if (
                not types_equal(tacc(value, "type"), elem)
                and not _any_accepts(elem, tacc(value, "type"))
                and not self._accepts_protocol(elem, tacc(value, "type"))
                and not self._accepts_nominal(elem, tacc(value, "type"))
                and not self._accepts_phantom(elem, tacc(value, "type"))
            ):
                self.fail(node, "PS1003", "list.append takes an element of that list")
            push = _ir.call(
                _ir.module_callee("builtins", "list.append"),
                [dict_to_node(receiver), dict_to_node(value)],
                _mk_type({"kind": "none"}),
                _mk_span(span),
                "ps_list_push",
                "",
                -1,
            )
            self.prelude.append(_expr_node(push, span))
            return _const_none(span)
        elem = tacc(tacc(receiver, "type"), "elem")
        # In-place mutations go through a prelude call; reads return a value.
        suffix = {"int": "i64", "float": "f64", "str": "buf", "bytes": "buf"}.get(tacc(elem, "kind"))
        if suffix is None and tacc(elem, "kind") in {"list", "dict", "set"}:
            suffix = "obj"
        if attr == "sort":
            key_node = None
            desc = _const_int(0, span)
            for kw in node.keywords:
                if kw.arg == "reverse":
                    rv = self._expr(kw.value)
                    if tacc(rv, "kind") != "const" or tacc(tacc(rv, "type"), "kind") != "bool":
                        self.fail(node, "PS2003", "list.sort reverse is a constant bool")
                    desc = _const_int(1 if tacc(rv, "value") else 0, span)
                elif kw.arg == "key":
                    key_node = kw.value
                else:
                    self.fail(node, "PS2003", f"list.sort keyword {kw.arg} is not lowered")
            if node.args:
                self.fail(node, "PS2003", "list.sort expects 0 argument(s)")
            if key_node is not None:
                return self._list_sort_key(node, span, receiver, key_node)
            if suffix is None:
                self.fail(node, "PS2002", "list.sort is lowered for int, float, str, and bytes elements")
            call = self._abi_call(
                "builtins", "list.sort", [receiver, desc], {"kind": "none"}, f"ps_seq_sort_{suffix}", span
            )
            self.prelude.append(_expr_node(call, span))
            return _const_none(span)
        self._reject_keywords(node)
        mutating = {"extend", "insert", "remove", "reverse"}
        if attr in mutating | {"index", "count", "pop"}:
            if suffix is None and attr != "reverse":
                self.fail(node, "PS2002", f"list.{attr} is lowered for int, float, str, and bytes elements")
            if attr == "extend":
                if len(node.args) != 1:
                    self.fail(node, "PS2003", "list.extend expects 1 argument(s)")
                other = self._expr(node.args[0])
                if tacc(tacc(other, "type"), "kind") != "list" or tget(tacc(other, "type"), "set"):
                    self.fail(node, "PS1003", "list.extend takes a list")
                self._expect(node, tacc(tacc(other, "type"), "elem"), elem, "list.extend element")
                call = self._abi_call(
                    "builtins", "list.extend", [receiver, other], {"kind": "none"}, "ps_seq_extend", span
                )
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            if attr == "insert":
                if len(node.args) != 2:
                    self.fail(node, "PS2003", "list.insert expects 2 argument(s)")
                index = self._expr(node.args[0])
                self._expect(node, tacc(index, "type"), {"kind": "int"}, "list.insert index")
                value = self._expr(node.args[1], elem)
                self._expect(node, tacc(value, "type"), elem, "list.insert element")
                call = self._abi_call(
                    "builtins",
                    "list.insert",
                    [receiver, index, value],
                    {"kind": "none"},
                    f"ps_seq_insert_{suffix}",
                    span,
                )
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            if attr == "remove":
                if suffix == "obj":
                    self.fail(
                        node, "PS2002", "list.remove needs structural equality, which object elements do not carry"
                    )
                if len(node.args) != 1:
                    self.fail(node, "PS2003", "list.remove expects 1 argument(s)")
                value = self._expr(node.args[0], elem)
                self._expect(node, tacc(value, "type"), elem, "list.remove element")
                call = self._abi_call(
                    "builtins", "list.remove", [receiver, value], {"kind": "none"}, f"ps_seq_remove_{suffix}", span
                )
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            if attr == "reverse":
                if node.args:
                    self.fail(node, "PS2003", "list.reverse expects 0 argument(s)")
                call = self._abi_call("builtins", "list.reverse", [receiver], {"kind": "none"}, "ps_seq_reverse", span)
                self.prelude.append(_expr_node(call, span))
                return _const_none(span)
            if attr in {"index", "count"}:
                if suffix == "obj":
                    self.fail(
                        node, "PS2002", f"list.{attr} needs structural equality, which object elements do not carry"
                    )
                if len(node.args) != 1:
                    self.fail(node, "PS2003", f"list.{attr} expects 1 argument(s)")
                value = self._expr(node.args[0], elem)
                self._expect(node, tacc(value, "type"), elem, f"list.{attr} element")
                return self._abi_call(
                    "builtins", f"list.{attr}", [receiver, value], {"kind": "int"}, f"ps_seq_{attr}_{suffix}", span
                )
            if len(node.args) > 1:
                self.fail(node, "PS2003", "list.pop expects at most 1 argument(s)")
            index = self._expr(node.args[0]) if node.args else _const_int(-1, span)
            self._expect(node, tacc(index, "type"), {"kind": "int"}, "list.pop index")
            return self._abi_call("builtins", "list.pop", [receiver, index], elem, f"ps_seq_pop_{suffix}", span)
        if attr == "clear":
            if node.args:
                self.fail(node, "PS2003", "list.clear expects 0 argument(s)")
            # In place, exactly like CPython: aliases keep watching the same
            # object drain. The element kind picks the release walk; kinds
            # outside the ownership system (tuples, class instances) drain
            # with the scalar len-only clear, matching every other mutation
            # shim's ownership discipline today.
            clear_sym = "ps_seq_clear_i64"
            if suffix == "f64":
                clear_sym = "ps_seq_clear_f64"
            elif suffix == "buf":
                clear_sym = "ps_seq_clear_buf"
            elif suffix == "obj":
                clear_sym = "ps_seq_clear_obj"
            call = self._abi_call("builtins", "list.clear", [receiver], {"kind": "none"}, clear_sym, span)
            self.prelude.append(_expr_node(call, span))
            return _const_none(span)
        if attr == "copy":
            if node.args:
                self.fail(node, "PS2003", "list.copy expects 0 argument(s)")
            return self._abi_call(
                "builtins",
                "list.copy",
                [
                    receiver,
                    _const_int(0, span),
                    _const_int(0, span),
                    _const_int(0, span),
                    _const_int(0, span),
                    _const_int(1, span),
                ],
                {"kind": "list", "elem": elem},
                "ps_seq_slice",
                span,
            )
        # The generic wording, byte-identical to the dispatch tail, keeps
        # the fenced list-method probes' IR unchanged.
        self.fail(node, "PS2001", f"call of attribute is not lowered ({_dotted(node.func)})")
        raise AssertionError("unreachable")

    def _set_method(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        assert isinstance(node.func, ast.Attribute)
        attr = node.func.attr
        if attr in {"add", "discard", "remove"}:
            if self._receiver_is_frozen(node, receiver):
                self.fail(node, "PS2002", "frozenset has no mutating methods")
            self._reject_keywords(node)
            if len(node.args) != 1:
                self.fail(node, "PS2003", f"set.{attr} expects 1 argument(s)")
            if tacc(receiver, "kind") != "name" and not (attr == "add" and tacc(receiver, "kind") == "attr"):
                self.fail(node, "PS2002", f"set.{attr} needs a name")
            elem = tacc(tacc(receiver, "type"), "elem")
            value = self._expr(node.args[0], elem)
            if not types_equal(tacc(value, "type"), elem):
                self.fail(node, "PS1003", f"set.{attr} takes an element of that set")
            if attr == "add":
                hay = (
                    receiver
                    if tacc(receiver, "kind") == "attr"
                    else _name(str(tacc(receiver, "id")), tacc(receiver, "type"), span)
                )
                self.prelude.extend(self._set_insert_stmts(hay, tacc(receiver, "type"), value, span))
                return _const_none(span)
            # discard removes when present; remove raises KeyError when absent.
            slot = self._temp("elt")
            tset(self.locals, slot, elem)
            hay = _name(tacc(receiver, "id"), tacc(receiver, "type"), span)
            needle = _name(slot, elem, span)
            drop = _mod_call("builtins", "list.remove", [hay, needle], {"kind": "none"}, span)
            tset(drop, "symbol", f"ps_seq_remove_{'i64' if tacc(elem, 'kind') == 'int' else 'buf'}")
            else_body = [_raise_keyerror(span)] if attr == "remove" else []
            self.prelude.append(_assign(slot, value, span))
            cond = _contains_node(_name(str(tacc(receiver, "id")), tacc(receiver, "type"), span), needle, False, span)
            self.prelude.append(_if_node(cond, [_expr_node(drop, span)], else_body, span))
            return _const_none(span)
        if attr in {"union", "intersection"}:
            self._reject_keywords(node)
            if len(node.args) != 1:
                self.fail(node, "PS2003", f"set.{attr} expects 1 argument(s)")
            elem = tacc(tacc(receiver, "type"), "elem")
            other = self._expr(node.args[0])
            if tacc(tacc(other, "type"), "kind") != "list" or not types_equal(tacc(tacc(other, "type"), "elem"), elem):
                self.fail(node, "PS1003", f"set.{attr} takes a list or set of the same element type")
            return self._set_algebra(span, receiver, other, "union" if attr == "union" else "inter")
        self.fail(node, "PS2001", "set.add is the only lowered set method")
        raise AssertionError("unreachable")

    def _dict_keys(self, node: ast.Call, span: dict[str, Any], receiver: dict[str, Any]) -> dict[str, Any]:
        self._reject_keywords(node)
        if node.args:
            self.fail(node, "PS2003", "dict.keys expects 0 argument(s)")
        key_t = tacc(tacc(receiver, "type"), "key")
        if tacc(key_t, "kind") not in {"int", "str"}:
            self.fail(node, "PS2002", "dict keys are int or str")
        typ = {"kind": "list", "elem": key_t}
        folded = _const_dict_keys(receiver, typ, span)
        if folded is not None:
            return folded
        return self._abi_call("builtins", "dict.keys", [receiver], typ, "ps_dict_keys", span)

    def _receiver_is_frozen(self, node: ast.Call, receiver: dict[str, Any]) -> bool:
        if tget(receiver, "frozen"):
            return True
        assert isinstance(node.func, ast.Attribute)
        return self._binding_is_frozen(node.func.value)

    def _place_nodes(self, node: ast.Call, names: list[str]) -> list[ast.expr | None]:
        if any(kw.arg is None for kw in node.keywords):
            self.fail(node, "PS2002", kwargs_call_note())
        if len(node.args) > len(names):
            self.fail(node, "PS2003", "too many positional arguments")
        slots: list[ast.expr | None] = [None] * len(names)
        for index, arg in enumerate(node.args):
            tset(slots, index, arg)
        seen: set[str] = set()
        for kw in node.keywords:
            assert kw.arg is not None
            if kw.arg not in names:
                self.fail(kw, "PS2003", f"unexpected keyword argument {kw.arg}")
            index = names.index(kw.arg)
            if slots[index] is not None or kw.arg in seen:
                self.fail(kw, "PS2003", f"{kw.arg} given more than once")
            seen.add(kw.arg)
            tset(slots, index, kw.value)
        return slots


def _const_dict_keys(receiver: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
    """A dict literal's keys are already the list the IR builds, in insertion order."""

    if _maybe_node_kind(receiver) != "dict":
        return None
    elems: list[dict[str, Any]] = []
    seen: list[str] = []
    pairs: list[dict[str, Any]] = tacc(receiver, "pairs")
    for pair in pairs:
        key: dict[str, Any] = tacc(pair, "key")
        if _maybe_node_kind(key) != "const":
            return None
        kval: str = tacc(key, "value")
        if kval in seen:
            continue
        seen.append(kval)
        elems.append(key)
    return _list_node(elems, typ, span)
