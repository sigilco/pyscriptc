"""Call and intrinsic lowering for the lowerer.

Split out of `__init__.py` as E0 move 4 (calls and intrinsics land together:
they share the `_call_name` / `_call_attr` dispatch). `Lowerer` composes this
mixin in. The area owns the name-call dispatcher, the argument fitters, the
builtin container calls (`set`, `frozenset`, `bool`, `list`), and the `re`
pattern helpers. The attribute-call family moved verbatim to
`lower._call_attr`, which composes here as `CallAttrMixin`; the wave-call
family (the `math` rows, the fixed-spec wave call and the `json`/`struct`
bodies) moved verbatim to `lower._calls_more`, which composes here as
`CallsMoreMixin`.

Module-level helpers used only here stay here (`_const_set`,
`_float_special_arg`); the ones the wave family needs moved with it
(`_const_float_text`, `_const_text`, `_capturing_groups`,
`_struct_arg_kinds`), and the rest of the shared leaves stay in `_core.py`.
The boundary calls in both directions stay `self._method()` so the move is
behavior-identical.
"""

from __future__ import annotations

import ast
import copy
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc.builtins import EXCEPTIONS, RESERVED_EXCEPTIONS, builtin_spec
from pyscriptc.errors import span_of
from pyscriptc.ir import type_key, types_equal
from pyscriptc.lower._annotations import _type_slug
from pyscriptc.lower._call_attr import CallAttrMixin
from pyscriptc.lower._calls_more import (  # noqa: F401  (the moved helpers stay exported)
    _ASCII_SPACE,
    _FLOAT_WORDS,
    CallsMoreMixin,
    _capturing_groups,
    _const_float_text,
    _const_text,
    _struct_arg_kinds,
    _t_class,
    _t_leaf,
    _t_list,
    _type_name,
)
from pyscriptc.lower._core import (
    Fence,
    _assign,
    _attr,
    _binary_int,
    _compare,
    _concat_str,
    _const_bool,
    _const_int,
    _const_str,
    _has_typevar,
    _item,
    _len_call,
    _mk_span,
    _mk_type,
    _name,
    _show,
    _sig_typevars,
    _zero,
)
from pyscriptc.lower._expr import _builtin_call
from pyscriptc.reflection import kwargs_call_note, typing_note
from pyscriptc.reprspec import elementwise_repr_ast, elementwise_reprable
from pyscriptc.restlower import _static_builtin_fold, builtin_call
from pyscriptc.restlower._dataclasses import container_factory, factory_value
from pyscriptc.restlower._folds import _static_scalar
from pyscriptc.tacc import tacc, tget, thas, tset
from pyscriptc.targetfamilies import is_mobile_target_name
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _type_kind(typ: dict[str, Any]) -> str:
    """The kind tag of a type record: int, float, bool, str, bytes, list,
    dict, class, exc, func, any or none."""

    kind: str = tacc(typ, "kind")
    return kind


def _maybe_type_kind(typ: dict[str, Any]) -> str | None:
    """The kind tag of a type record, or None when the record carries none."""

    if not thas(typ, "kind"):
        return None
    return _type_kind(typ)


def _node_kind(node: dict[str, Any]) -> str:
    """The kind tag of an IR node: call, const, name, list, attr, ..."""

    kind: str = tacc(node, "kind")
    return kind


def _maybe_node_kind(node: dict[str, Any]) -> str | None:
    """The kind tag of an IR node, or None when the node carries none."""

    if not thas(node, "kind"):
        return None
    return _node_kind(node)


def _node_type_kind(node: dict[str, Any]) -> str:
    """The kind tag of the type record an IR node carries."""

    typ: dict[str, Any] = tacc(node, "type")
    return _type_kind(typ)


def _node_type(node: dict[str, Any]) -> dict[str, Any]:
    """The type record an IR node carries."""

    typ: dict[str, Any] = tacc(node, "type")
    return typ


def _replay_tuple_default(lo: Any, marker: dict[str, Any], span: dict[str, Any], node: ast.AST) -> dict[str, Any]:
    """The per-site replay of a tuple-default marker.

    A fixed-shape tuple replays into a fresh record (CPython shares one
    tuple; value-identical replay here). A variadic-tuple default - the
    `tuple[X, ...]` annotation, carried as the list representation -
    replays into a fresh list display instead: the container is mutable,
    so sharing one object across constructions would leak one instance's
    append into every other (issue #2007).
    """
    typ = tget(marker, "type", {})
    if tget(typ, "kind") == "list":
        return _list_node(list(tacc(marker, "elems")), typ, span)
    return lo._materialize_tuple(list(tacc(marker, "elems")), span, node)


def _list_node(elems: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The list display node."""

    return _ir.list_lit([dict_to_node(elem) for elem in elems], _mk_type(typ), _mk_span(span))


def _dict_node(pairs: list[Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The dict display node; a pair is the `{"key": .., "value": ..}` dict."""

    return _ir.dict_lit(
        [_ir.Pair(dict_to_node(tacc(pair, "key")), dict_to_node(tacc(pair, "value"))) for pair in pairs],
        _mk_type(typ),
        _mk_span(span),
    )


def _maybe_node_type_kind(node: dict[str, Any]) -> str | None:
    """The kind tag of the type record an IR node carries, or None when the
    node carries no type record."""

    if not thas(node, "type"):
        return None
    return _node_type_kind(node)


class CallsMixin(CallsMoreMixin, CallAttrMixin):
    def _call_name(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        assert isinstance(node.func, ast.Name)
        name = node.func.id
        compat_names = getattr(self, "parse_names", {})
        intrinsic = compat_names.get(name) if isinstance(compat_names, dict) else None
        if intrinsic == "parse":
            return self._parse_call(node, span)
        if intrinsic == "dump":
            return self._dump_call(node, span)
        if name == "super":
            self.fail(node, "PS2002", "super is not lowered")
        if name == "all":
            return self._all_any(node, span, True)
        if name == "any":
            return self._all_any(node, span, False)
        if name == "set":
            return self._set_call(node, span, expect)
        if name == "frozenset":
            return self._frozenset_call(node, span, expect)
        if name == "bool":
            return self._bool_call(node, span)
        if name == "dict" and len(node.args) == 1 and not node.keywords and self._is_environ(node.args[0]):
            # `dict(os.environ)` (issue #1819): the snapshot copy, the same
            # materialization os.environ.copy() answers.
            str_pair = {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "str"}}
            return self._abi_call("os", "environ.copy", [], str_pair, "ps_os_environ_copy", span)
        if name == "dict" and len(node.args) == 1 and not node.keywords:
            # dict(d): the shallow copy constructor - keys and values are
            # shared, exactly the copy.copy semantics ps_copy_map memcpy's.
            # dict() of a non-dict iterable-of-pairs is not lowered.
            copied_src = self._expr(node.args[0])
            copied_t = tacc(copied_src, "type")
            if _type_kind(copied_t) == "dict":
                return self._abi_call("builtins", "dict", [copied_src], copied_t, "ps_copy_map", span)
        if name == "dict" and not node.args and not node.keywords:
            # dict(): the empty display spelled as a call. The type comes
            # from the expect channel only - the accumulated-type pass or
            # an annotation - since the constructor itself says nothing.
            if expect is None or _type_kind(expect) != "dict":
                self.fail(node, "PS1001", "an empty dict() needs the type its writes or annotation prove")
            return _dict_node([], expect, span)
        if name == "dict" and not node.args and node.keywords and all(kw.arg is not None for kw in node.keywords):
            # dict(k=v, ...): the keyword constructor is exactly the dict
            # display {"k": v} - string keys in written order, one entry per
            # keyword - so the lowering is the display itself, the dynval
            # boxing and the expect-driven value type included.
            display = ast.Dict(
                keys=[ast.Constant(value=kw.arg) for kw in node.keywords],
                values=[kw.value for kw in node.keywords],
            )
            return self._dict(display, span, expect)
        if name == "list":
            return self._list_call(node, span, expect)
        if name == "hash" and not node.keywords and len(node.args) == 1:
            arg = self._expr(node.args[0])
            folded = _static_builtin_fold("hash", arg, span, fence=self)
            if folded is not None:
                return folded
            if _node_type_kind(arg) == "class" and not tget(tacc(arg, "type"), "island"):
                called = self._hash_dispatch(node, arg, span)
                if called is not None:
                    return called
                # Neither dunder defined: the emit's identity hash answers
                # (divergence 98), so the lowered int result carries it.
                return self._abi_call("builtins", "hash", [arg], {"kind": "int"}, "ps_hash_identity", span)
        if name == "format" and not node.keywords and len(node.args) == 2:
            arg = self._expr(node.args[0])
            spec = self._expr(node.args[1])
            if _node_type_kind(arg) == "class" and not tget(tacc(arg, "type"), "island"):
                cname = str(tget(tacc(arg, "type"), "name"))
                if self._definer(cname, "__format__") is not None:
                    called = self._dunder_call(node, arg, "__format__", [spec], span)
                    if called is not None:
                        return called
                folded = _static_scalar(spec)
                if isinstance(folded, str) and folded == "":
                    called = self._dunder_call(node, arg, "__str__", [], span)
                    if called is None:
                        called = self._dunder_call(node, arg, "__repr__", [], span)
                    if called is not None:
                        return called
                    self.fail(node, "PS2002", f"{cname} defines neither __str__ nor __repr__")
                self.fail(node, "PS2002", "a non-empty format spec on a class without __format__ is not lowered")
        if name == "callable" and not node.keywords and len(node.args) == 1:
            # callable(x) folds statically: the subset's types are closed,
            # so the answer is the type's own fact - a func value or a class
            # with a visible __call__ is callable, everything else is not.
            # dynval's closed sum carries no callable arm. Island objects
            # are arbitrary python: the fold stays honest and fences.
            carg = self._expr(node.args[0])
            ckind = _node_type_kind(carg)
            ctype = tacc(carg, "type")
            if ckind == "func":
                return _const_bool(True, span)
            if ckind == "class":
                if tget(ctype, "island"):
                    self.fail(node, "PS2002", "callable of an island value is not lowered")
                cname = str(tget(ctype, "name"))
                return _const_bool(self._definer(cname, "__call__") is not None, span)
            if ckind in {"int", "float", "str", "bytes", "bool", "list", "dict", "tuple", "set", "none", "dynval"}:
                return _const_bool(False, span)
            self.fail(node, "PS2002", f"callable of {ckind} is not lowered")
        found = builtin_call(self, node, span)
        if found is not None:
            return found
        if name in self.newtypes:
            # The phantom constructor is the zero-cost retyping: CPython's
            # NewType is the identity function at runtime, so the argument
            # expression is the whole lowering and only the compile-time
            # type tag changes. The argument must already type as the base
            # (exactly, or as a phantom whose chain walks through it): the
            # constructor is the one place a plain value becomes the proof.
            if len(node.args) != 1 or node.keywords:
                self.fail(node, "PS2003", f"{name} takes one argument")
            arg = self._expr(node.args[0])
            want_base = self.newtypes[name]
            got = tacc(arg, "type")
            if not types_equal(got, want_base) and not self._accepts_phantom(want_base, got):
                self.fail(node, "PS1003", f"{name} takes {_show(want_base)}, not {_show(got)}")
            tset(arg, "type", self._phantom_type(name))
            return arg
        if name in self.type_aliases:
            note = typing_note(name)
            if note is not None:
                self.fail(node, "PS2002", note)
            self.fail(node, "PS2002", f"{name} is a typing name and is not a value")
        if name in self.typevars:
            self.fail(node, "PS2002", f"{name} is a TypeVar and is not a value")
        if name in {"int", "float", "len", "str", "id", "bytes", "bytearray"}:
            if name == "float":
                special = _float_special_arg(node)
                if special is not None:
                    return _ir.const_node(_ir.P_STR, special, _ir.t_leaf("float"), _mk_span(span))
            if name == "str" and (node.keywords or len(node.args) > 1):
                return self._str_constructor_slots(node, span, expect)
            if name not in {"int", "bytes", "bytearray"}:
                self._reject_keywords(node)
            args = [self._expr(arg) for arg in node.args]
            if name in {"int", "float"} and len(args) >= 1:
                args[0] = self._opt_arg_or_type_error(name, args[0], span)
            if name == "int" and node.args and (len(node.args) == 2 or node.keywords):
                # The `base` row: `int(text, base)` positional and `int(text,
                # base=N)` keyword are the same call; an unknown keyword name
                # stays fenced below.
                if len(node.args) == 2 and any(kw.arg == "base" for kw in node.keywords):
                    self.fail(node, "PS2003", "int got base given more than once")
                named = [kw.arg for kw in node.keywords if kw.arg not in {None, "base"}]
                if named:
                    self.fail(node, "PS2003", f"unexpected keyword argument {named[0]}")
                if any(kw.arg is None for kw in node.keywords):
                    self.fail(node, "PS2002", "**kwargs are not lowered")
                kind = _node_type_kind(args[0])
                if kind not in {"str", "bytes"}:
                    self.fail(node, "PS2003", "int with an explicit base takes a str or bytes value")
                if len(node.args) == 1:
                    base_node = next(kw.value for kw in node.keywords if kw.arg == "base")
                    if isinstance(base_node, ast.Constant) and isinstance(base_node.value, int):
                        if base_node.value == 0:
                            self.fail(node, "PS2003", "int base 0 is not lowered")
                        if base_node.value < 2 or base_node.value > 36:
                            self.fail(node, "PS2003", "int lowers base 2 to 36 only")
                    args.append(self._expr(base_node, _t_leaf("int")))
                elif _node_type_kind(args[1]) != "int":
                    self.fail(node, "PS2003", "int base is int")
                return self._abi_call("builtins", "int", args, _t_leaf("int"), "ps_int_from_base", span)
            if name == "bytes":
                # The constructor's three shapes dispatch on the argument
                # types: the int list is the byte values, the int is that
                # many zero bytes, the str is the utf-8 bytes it already
                # carries - the encoding keyword being exactly the no-op
                # the subset's single encoding makes it, with the same
                # spellings write_text accepts.
                if len(args) == 0:
                    empty = [_const_int(0, span)]
                    return self._abi_call("builtins", "bytes", empty, _t_leaf("bytes"), "ps_bytes_zero", span)
                if len(args) == 1 and _node_type_kind(args[0]) == "class":
                    # The tuple form (issue #2045): fixed tuples are record
                    # classes with positional fields, so the byte values
                    # unroll into the list the runtime helper reads. The
                    # argument pins once and the fields read the pin, keeping
                    # the evaluation count honest for side-effecting arguments.
                    cls = self.classes.get(tget(tacc(args[0], "type"), "name", ""), {})
                    if tget(cls, "tuple"):
                        fields = tget(cls, "fields", [])
                        if any(_type_kind(tacc(field, "type")) != "int" for field in fields):
                            self.fail(node, "PS2003", "bytes takes a tuple of int")
                        pin = self._temp("btup")
                        tset(self.locals, pin, tacc(args[0], "type"))
                        self.prelude.append(_assign(pin, args[0], span))
                        elems = [
                            _attr(_name(pin, tacc(args[0], "type"), span), tacc(field, "name"), {"kind": "int"}, span)
                            for field in fields
                        ]
                        listlit = _list_node(elems, {"kind": "list", "elem": {"kind": "int"}}, span)
                        return self._abi_call(
                            "builtins", "bytes", [listlit], _t_leaf("bytes"), "ps_bytes_from_ints", span
                        )
                if len(args) == 1 and _node_type_kind(args[0]) == "list" and not tget(tacc(args[0], "type"), "set"):
                    if _type_kind(tacc(tacc(args[0], "type"), "elem")) != "int":
                        self.fail(node, "PS2003", "bytes takes a list of int")
                    return self._abi_call("builtins", "bytes", args, _t_leaf("bytes"), "ps_bytes_from_ints", span)
                if len(args) == 1 and _node_type_kind(args[0]) == "int":
                    return self._abi_call("builtins", "bytes", args, _t_leaf("bytes"), "ps_bytes_zero", span)
                if len(args) in {1, 2} and _node_type_kind(args[0]) == "str":
                    if len(args) == 2:
                        if node.keywords:
                            self.fail(node, "PS2003", "bytes encoding given more than once")
                        enc_node = node.args[1]
                        if not isinstance(enc_node, ast.Constant) or enc_node.value not in {"utf-8", "utf8"}:
                            self.fail(node, "PS2001", "bytes encoding is utf-8")
                    else:
                        # CPython raises TypeError on the bare str: the
                        # encoding is required. The shape is static, so the
                        # fence answers at compile time instead.
                        enc = next((kw for kw in node.keywords if kw.arg == "encoding"), None)
                        others = [kw.arg for kw in node.keywords if kw.arg != "encoding"]
                        if enc is None or others:
                            self.fail(node, "PS2003", "bytes of a str needs the encoding, like CPython's TypeError")
                        if not isinstance(enc.value, ast.Constant) or enc.value.value not in {"utf-8", "utf8"}:
                            self.fail(node, "PS2001", "bytes encoding is utf-8")
                    return self._abi_call("builtins", "bytes", args[:1], _t_leaf("bytes"), "ps_bytes_encode", span)
                if len(args) == 1 and _node_type_kind(args[0]) == "bytearray":
                    # `bytes(ba)` (issue #2477): the freeze conversion, a
                    # copy always - the immutable result must never observe
                    # the mutable source's later writes.
                    return self._abi_call("builtins", "bytes", args, _t_leaf("bytes"), "ps_bytes_of_ba", span)
                self.fail(node, "PS2003", "bytes takes a list of int, an int, or a str with the utf-8 encoding")
            if name == "bytearray":
                # The constructor mirrors the bytes shapes (issue #2477),
                # the product being the mutable packed byte sequence: the
                # int list narrows with CPython's range check, the int is
                # that many zero bytes, the bytes and str contents copy
                # always - mutating the result must never reach the
                # immutable source.
                if len(args) == 0 and not node.keywords:
                    return self._abi_call(
                        "builtins", "bytearray", [_const_int(0, span)], _t_leaf("bytearray"), "ps_ba_zero", span
                    )
                if len(args) == 1 and _node_type_kind(args[0]) == "int":
                    return self._abi_call("builtins", "bytearray", args, _t_leaf("bytearray"), "ps_ba_zero", span)
                if len(args) == 1 and _node_type_kind(args[0]) == "list" and not tget(tacc(args[0], "type"), "set"):
                    if _type_kind(tacc(tacc(args[0], "type"), "elem")) != "int":
                        self.fail(node, "PS2003", "bytearray takes a list of int")
                    return self._abi_call("builtins", "bytearray", args, _t_leaf("bytearray"), "ps_ba_from_ints", span)
                if len(args) == 1 and _node_type_kind(args[0]) == "bytes":
                    return self._abi_call("builtins", "bytearray", args, _t_leaf("bytearray"), "ps_ba_copy_of", span)
                if len(args) == 1 and _node_type_kind(args[0]) == "bytearray":
                    return self._abi_call("builtins", "bytearray", args, _t_leaf("bytearray"), "ps_ba_copy_ba", span)
                if len(args) in {1, 2} and _node_type_kind(args[0]) == "str":
                    if len(args) == 2:
                        if node.keywords:
                            self.fail(node, "PS2003", "bytearray encoding given more than once")
                        enc_node = node.args[1]
                        if not isinstance(enc_node, ast.Constant) or enc_node.value not in {"utf-8", "utf8"}:
                            self.fail(node, "PS2001", "bytearray encoding is utf-8")
                    else:
                        # CPython raises TypeError on the bare str: the
                        # encoding is required. The shape is static, so the
                        # fence answers at compile time instead.
                        enc = next((kw for kw in node.keywords if kw.arg == "encoding"), None)
                        others = [kw.arg for kw in node.keywords if kw.arg != "encoding"]
                        if enc is None or others:
                            self.fail(node, "PS2003", "bytearray of a str needs the encoding, like CPython's TypeError")
                        if not isinstance(enc.value, ast.Constant) or enc.value.value not in {"utf-8", "utf8"}:
                            self.fail(node, "PS2001", "bytearray encoding is utf-8")
                    return self._abi_call(
                        "builtins", "bytearray", args[:1], _t_leaf("bytearray"), "ps_ba_copy_of", span
                    )
                self.fail(
                    node,
                    "PS2003",
                    "bytearray takes a list of int, an int, a bytes or bytearray value, or a str with the utf-8"
                    " encoding",
                )
            if len(args) == 1:
                folded = _static_builtin_fold(name, args[0], span, fence=self)
                if folded is not None:
                    return folded
            if name == "float" and len(args) == 1 and tget(tacc(args[0], "type"), "island"):
                # float(island_scalar): the island holds the number (a numpy
                # scalar is the shape that matters), so the conversion is
                # the unmarshal into the annotated type - the value crosses
                # the boundary once, as every island scalar read does. The
                # float marshalling accepts every numeric arm (float, int,
                # bool) exactly as CPython's float() does, so the fusion is
                # sound; int() is NOT here because its valid inputs (bool,
                # float) fail the strict int marshalling - int() of an
                # island value fences instead of breaking at runtime.
                return self._island_unmarshal(args[0], _t_leaf(name), span, node)
            spec = builtin_spec(name, [tacc(arg, "type") for arg in args])
            if (
                name == "str"
                and len(args) == 1
                and _node_type_kind(args[0]) == "class"
                and tacc(tacc(args[0], "type"), "name") == "nddtype"
            ):
                # str() of a dtype object is its name, numpy's spelling
                # (`str(arr.dtype)` is the duck-typing interop reads).
                return _attr(args[0], "name", _t_leaf("str"), span)
            if spec is None and name == "str" and len(args) == 1 and tget(tacc(args[0], "type"), "optional"):
                # str(next(it, None)): unbox the tagged optional, print
                # "None" for the untagged arm, str(_val) otherwise.
                return self._str_of_opt(node, args[0], span)
            if spec is None and name == "str" and len(args) == 1 and _node_type_kind(args[0]) == "union":
                # print/str over a mixed union dispatch on the closed tag;
                # each arm then uses its exact static conversion.
                return self._union_str(args[0], node, span)
            if spec is None and name == "str" and len(args) == 1 and _node_type_kind(args[0]) == "dynval":
                # str(v) on a tagged dynamic value (issue #1226): the runtime's
                # own str form of the cell, the same one print uses: the str
                # arm's text, every other arm's repr.
                return self._abi_call("builtins", "dyn.str", [args[0]], _t_leaf("str"), "ps_dyn_str_form", span)
            if spec is None and name == "str" and len(args) == 1 and _node_type_kind(args[0]) in {"list", "dict"}:
                # str() of a container is the repr spelling, which the %r
                # format engine already owns; scalar members only, the same
                # fence repr() applies.
                ctype = _node_type(args[0])
                if tget(ctype, "set"):
                    self.fail(node, "PS2002", "str of a set is not lowered")
                if _node_type_kind(args[0]) == "list":
                    if _type_kind(tacc(ctype, "elem")) in {"class", "list"} and elementwise_reprable(
                        tacc(ctype, "elem"), self.classes
                    ):
                        # str() of a list of models is the elementwise repr
                        # join (issue #1895) - the list str IS the repr -
                        # and a nested list element recurses through the
                        # same rewrite.
                        return self._expr(elementwise_repr_ast(node.args[0]))
                    if _type_kind(tacc(ctype, "elem")) not in {"int", "float", "str", "bytes"}:
                        self.fail(node, "PS2002", "str needs scalar list elements")
                else:
                    if _type_kind(tacc(ctype, "key")) not in {"int", "str"} or _type_kind(tacc(ctype, "value")) not in {
                        "int",
                        "float",
                        "str",
                        "bytes",
                    }:
                        self.fail(node, "PS2002", "str needs scalar dict keys and values")
                fmt = _const_str("%r", span)
                expr = self._abi_call("builtins", "format", [fmt, args[0]], _t_leaf("str"), "ps_str_format", span)
                tset(expr, "format_style", "percent")
                return expr
            if spec is None:
                if name == "len" and len(args) == 1 and _node_type_kind(args[0]) == "union":
                    return self._union_len(args[0], node, span)
                if name in {"str", "len"} and len(args) == 1 and _node_type_kind(args[0]) == "class":
                    if name == "len":
                        # len of a fixed tuple is the arity, a compile-time
                        # constant: the tuple record carries its fields.
                        cls = self.classes.get(str(tget(tacc(args[0], "type"), "name", "")), {})
                        if tget(cls, "tuple"):
                            return _const_int(len(tget(cls, "fields", [])), span)
                    if name == "len" and not tget(tacc(args[0], "type"), "island"):
                        # The len resolution (decision 2026-11-23, O3b): the
                        # `__len__` definer with the negative-result check.
                        called = self._len_dispatch(node, args[0], span)
                        if called is not None:
                            return called
                    else:
                        if name == "str" and tget(tacc(args[0], "type"), "island"):
                            # str() of an island handle is the __str__ invoke
                            # island-side, the result unmarshalled back (the
                            # numpy print shape): object.__str__ falls back to
                            # the type's __repr__ exactly the way CPython's
                            # str() does, so the invoke IS the conversion.
                            return self._island_str_convert(args[0], span)
                        called = self._dunder_call(node, args[0], {"str": "__str__", "len": "__len__"}[name], [], span)
                        if called is None and name == "str":
                            called = self._dunder_call(node, args[0], "__repr__", [], span)
                        if called is not None:
                            return called
                        if name == "str":
                            # str() of the datetime family is the isoformat
                            # spelling (issue #1819): the datetime with a
                            # space separator, the date and the time
                            # exactly. The classes are closed, so no user
                            # dunder can answer first.
                            dtname = str(tget(tacc(args[0], "type"), "name"))
                            dtsymbol = {
                                "DateTime": "ps_dt_str",
                                "Date": "ps_date_iso",
                                "Time": "ps_tod_iso",
                                "TimeDelta": "ps_td_str",
                                "TimeZone": "ps_tz_str",
                            }.get(dtname)
                            if dtsymbol is not None:
                                return self._abi_call("datetime", "str", args, {"kind": "str"}, dtsymbol, span)
                hashable = args and _node_type_kind(args[0]) == "class" and not tget(tacc(args[0], "type"), "island")
                if name == "hash" and len(args) == 1 and hashable:
                    called = self._hash_dispatch(node, args[0], span)
                    if called is not None:
                        return called
                self.fail(node, "PS2003", f"{name} is not lowered for these arguments")
            if name == "float" and _node_type_kind(args[0]) == "int":
                return _ir.cast("int_to_float", dict_to_node(args[0]), _mk_type(spec), _mk_span(span))
            if name == "str" and _node_type_kind(args[0]) == "str":
                return args[0]
            if name == "str" and _node_type_kind(args[0]) == "none":
                # None is not a runtime value; str(None) folds at lowering.
                return _ir.const_node(_ir.P_STR, "None", _mk_type(spec), _mk_span(span))
            if name == "str" and _node_type_kind(args[0]) == "exc":
                # str(e) over a user exception class: CPython calls the
                # class's own `__str__`, and only a class without one
                # falls back to the base message (issue #448, the
                # iniconfig ParseError shape). The handler binds the
                # class name on the exception type, so the dunder
                # dispatch finds the class record.
                called = self._exc_str_dispatch(node, args[0], span)
                if called is not None:
                    return called
            if name == "int" and _node_type_kind(args[0]) in {"bytes", "str"}:
                return self._abi_call("builtins", "int", args, spec, "ps_int_from_bytes", span)
            return _ir.call(
                _ir.builtin(name),
                [dict_to_node(arg) for arg in args],
                _mk_type(spec),
                _mk_span(span),
                "",
                "",
                -1,
            )
        binding = self.bindings.get(name)
        if binding is not None:
            if binding.queued:
                self._queued(node, f"{binding.module}.{binding.attr}" if binding.attr else binding.module)
            if binding.kind == "erased":
                note = typing_note(name)
                if note is not None:
                    self.fail(node, "PS2002", note)
            if binding.kind == "func":
                return self._module_call(node, span, binding.module, binding.attr, expect)
            # boxed:begin
            if binding.kind == "island_member":
                return self._island_call(node, span, binding.module, binding.attr, expect)
            # boxed:end
            if binding.kind == "pyfunc":
                return self._linked_call(node, span, self.pkg_funcs[name], name, expect)
            # boxed:begin
            # The per-module plane split: the definition rides another
            # module's island floor, so the call crosses the boundary
            # through the boxed seam, namespaced by the defining module.
            if binding.kind == "island_floor":
                return self._island_floor_call(node, span, binding.module, binding.attr, expect)
            # An island class of another module instantiates through the same
            # namespaced trampoline: the class object is callable island-side,
            # so `Cls(...)` is one invoke keyed by (module, class name).
            if binding.kind == "island_floor_class":
                return self._island_floor_class_call(node, span, binding.module, binding.attr, expect)
            # boxed:end
            if binding.kind == "const" and self._ffi_module(binding.module) is not None:
                self.fail(node, "PS2002", f"{name} is a constant and is not a function")
            self.fail(node, "PS2002", f"{name} is not a function")
        # boxed:begin
        # An island class is instantiated island-side (issue #628): the class
        # object in the island namespace is callable, so the call site is the
        # existing `ps_island_fn_invoke` trampoline and the instance is a
        # handle.
        if name in self.island_classes:
            return self._island_fn_call(node, span, name, expect)
        # An island class of another module: the same trampoline with the
        # defining module's name in front of the callee key.
        floor = self.island_floor_classes.get(name)
        if floor is not None:
            module, cls = floor
            return self._island_floor_class_call(node, span, module, cls, expect)
        # boxed:end
        if name == "cls" and self.cls_class is not None:
            # `cls(...)` inside a classmethod constructs the receiver class:
            # the name reads the compile-time class id, so the call site is
            # that class's constructor (issue #447).
            return self._construct(node, span, self.cls_class)
        if name in self.class_aliases or name in self.classes:
            resolved = self.class_aliases.get(name, name)
            info = self.classes.get(resolved)
            is_user_exc = (
                info is not None
                and tget(info, "exception")
                and resolved not in EXCEPTIONS
                and resolved not in RESERVED_EXCEPTIONS
            )
            if is_user_exc:
                return self._user_exc_construct(node, resolved, info, span)
            return self._construct(node, span, resolved)
        ftype = self.locals.get(name, self.captures.get(name))
        if (
            ftype is not None
            and _type_kind(ftype) == "class"
            and thas(tget(self.classes.get(tget(ftype, "name", ""), {}), "methods", {}), "__call__")
        ):
            # An instance of a class with __call__ is itself callable:
            # `obj(...)` is the method call `obj.__call__(...)` (CPython's
            # type lookup), the filelock proxy shape.
            rewritten = ast.Call(
                func=ast.Attribute(
                    value=ast.Name(id=name, ctx=ast.Load()),
                    attr="__call__",
                    ctx=ast.Load(),
                ),
                args=node.args,
                keywords=node.keywords,
            )
            ast.copy_location(rewritten, node)
            receiver = self._expr(node.func)
            return self._method_call(rewritten, span, receiver)
        if ftype is not None and _type_kind(ftype) == "func":
            args = self._fill_args(node, self._callable_params(ftype), name)
            return _ir.call(
                _ir.value_callee(dict_to_node(_name(name, ftype, span))),
                [dict_to_node(arg) for arg in args],
                _mk_type(tacc(ftype, "return")),
                _mk_span(span),
                "",
                "",
                -1,
            )
        slot = self.global_slots.get(name)
        if slot is not None and tget(slot, "active") and _type_kind(tacc(slot, "type")) == "func":
            # A module-level callable bind (`h = f`, `@dec def`, partial):
            # read the pair cell back through the global slot.
            ftype = tacc(slot, "type")
            params = [{"name": f"_{index}", "type": typ} for index, typ in enumerate(tacc(ftype, "params"))]
            args = self._fill_args(node, params, name)
            return _ir.call(
                _ir.value_callee(dict_to_node(self._global_get(name, span))),
                [dict_to_node(arg) for arg in args],
                _mk_type(tacc(ftype, "return")),
                _mk_span(span),
                "",
                "",
                -1,
            )
        # boxed:begin
        # The boxed tier (issue #612): a call to a definition the planner
        # routed to the island lowers to the fn trampoline beside
        # `ps_island_call`. The check sits after the local/global reads (a
        # shadowing local or slot wins, like CPython's scoping) and before
        # the signature lookup, because a fenced definition still has a
        # signature but no lowered body to call. A generic sibling the
        # demotion cannot reach (issue #620) fences here: the island seed
        # cannot instantiate its monomorphizations.
        if name in self.island_fns:
            if name in self.generic_fns:
                self.fail(
                    node,
                    "PS2002",
                    f"{self.function or 'the caller'} runs on the island and cannot call the compiled "
                    f"function {name}: generic compiled function {name} cannot be demoted to the island; "
                    "the island-to-compiled seam is the `--emit binding` surface",
                )
            return self._island_fn_call(node, span, name, expect)
        # boxed:end
        if name in self.sigs:
            if name in self.generic_fns:
                return self._generic_call(node, span, name)
            params, ret = self.sigs[name]
            args = self._fill_args(node, params, name)
            if args is None:
                # A generator frame crossed into an iterator-shaped
                # parameter: the call lowers to the frame-specialized copy
                # instead (issue #441).
                return self._frame_call(node, span, name, params, ret)
            return _ir.call(
                _ir.function_callee(self._ir_name(name)),
                [dict_to_node(arg) for arg in args],
                _mk_type(ret),
                _mk_span(span),
                "",
                "",
                -1,
            )
        if name in EXCEPTIONS or name in RESERVED_EXCEPTIONS:
            return self._exc_construct(node, name, span)
        self.fail(node, "PS2002", f"call to {name} is not lowered")
        raise AssertionError("unreachable")

    def _callable_params(self, ftype: dict[str, Any]) -> list[dict[str, Any]]:
        """The call signature of a callable local.

        A nested def keeps its names and defaults; a Callable annotation
        carries bare types, so its parameters are positional only.
        """
        known = self.local_sigs.get(id(ftype))
        if known is not None and not any(tget(param, "vararg") or tget(param, "kwarg") for param in known[1]):
            return known[1]
        return [{"name": f"_{index}", "type": typ, "posonly": True} for index, typ in enumerate(tacc(ftype, "params"))]

    def _opt_arg_or_type_error(self, name: str, arg: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """`int(x)` on a tagged `str | None`: CPython raises TypeError for None.

        The tag is tested at the call; the unwrapped `_val` feeds the lowered
        conversion, so `int(m.group(1))` runs without a narrowing temp.
        """
        typ = tacc(arg, "type")
        if not tget(typ, "optional") or _type_kind(tacc(typ, "elem")) not in {"str", "bytes", "int", "float"}:
            return arg
        if _node_kind(arg) != "name":
            temp = self._temp("optarg")
            tset(self.locals, temp, typ)
            self.prelude.append(_assign(temp, arg, span))
            arg = _name(temp, typ, span)
        message = f"{name}() argument must be a string, a bytes-like object or a real number, not 'NoneType'"
        cond = _ir.unary(
            "not", dict_to_node(_attr(arg, "_tag", _t_leaf("bool"), span)), _ir.t_leaf("bool"), _mk_span(span)
        )
        raised = _ir.raise_stmt("TypeError", _mk_span(span), -1, dict_to_node(_const_str(message, span)))
        self.prelude.append(_ir.if_stmt(cond, [dict_to_node(raised)], [], _mk_span(span)))
        return _attr(arg, "_val", tacc(typ, "elem"), span)

    def _generic_call(self, node: ast.Call, span: dict[str, Any], name: str) -> dict[str, Any]:
        """A call to a generic function (`def ident(x: T) -> T`): unify the
        argument types with the signature's TypeVars, emit a specialized
        `ident.int`-style copy, and call it."""
        params, ret = self.sigs[name]
        mapping: dict[str, dict[str, Any]] = {}
        args = self._fill_generic_args(node, params, mapping, name)
        emit = self._fn_instance(node, name, params, ret, mapping)
        # Params whose TypeVar resolved to none drop from the emitted
        # signature; their args drop with them.
        args = [
            arg
            for arg, param in zip(args, params, strict=True)
            if _type_kind(self._subst(tacc(param, "type"), mapping, node)) != "none"
        ]
        return _ir.call(
            _ir.function_callee(self._ir_name(emit)),
            [dict_to_node(arg) for arg in args],
            _mk_type(self._subst(ret, mapping, node)),
            _mk_span(span),
            "",
            "",
            -1,
        )

    def _fn_instance(
        self,
        node: ast.Call,
        name: str,
        params: list[dict[str, Any]],
        ret: dict[str, Any],
        mapping: dict[str, dict[str, Any]],
    ) -> str:
        """Bind every signature TypeVar (from the args, else its bound) and
        queue the specialized body; returns the emitted function name."""
        tvars = _sig_typevars([*(tacc(param, "type") for param in params), ret])
        for tv in tvars:
            if tv not in mapping:
                bound = self._typevar_bound(tv, node)
                if bound is None:
                    self.fail(node, "PS1003", f"cannot infer {tv} for {name}")
                tset(mapping, tv, bound)
        key = (name, tuple((tv, type_key(mapping[tv])) for tv in tvars))
        emit = self.inst_fns.get(key)
        if emit is None:
            emit = f"{name}.{'_'.join(_type_slug(mapping[tv]) for tv in tvars)}"
            tset(self.inst_fns, key, emit)
            self.inst_queue.append((name, emit, dict(mapping)))
        return emit

    def _generic_arg(
        self,
        arg_node: ast.expr,
        param: dict[str, Any],
        mapping: dict[str, dict[str, Any]],
        node: ast.Call,
    ) -> dict[str, Any]:
        ptype = tacc(param, "type")
        if not _has_typevar(ptype):
            return self._expr(arg_node, ptype)
        value = self._expr(arg_node)
        self._unify(tacc(value, "type"), ptype, mapping, node, arg_node)
        return value

    def _tuple_fields_of(self, typ: dict[str, Any]) -> list[dict[str, Any]] | None:
        """The field types of a concrete tuple-typed value, or None when the
        type is not a lowered tuple class the table declares."""
        if typ is None or isinstance(typ, (str, int, bool, list)):
            return None
        info = self.classes.get(str(tget(typ, "name")))
        if info is None or not tget(info, "tuple"):
            return None
        return [tacc(field, "type") for field in tacc(info, "fields")]

    def _unify(
        self,
        got: dict[str, Any],
        want: dict[str, Any],
        mapping: dict[str, dict[str, Any]],
        node: ast.Call,
        arg_node: ast.expr,
    ) -> None:
        """Bind the TypeVars in `want` against the concrete `got`, or check the
        concrete parts match when nothing remains to bind."""
        if _type_kind(want) == "typevar":
            tv = tacc(want, "name")
            bound = self._typevar_bound(tv, node)
            existing = mapping.get(tv)
            if existing is not None:
                if not types_equal(existing, got):
                    self.fail(arg_node, "PS1003", f"{tv} is {_show(existing)}, not {_show(got)}")
                return
            if bound is not None:
                self._expect(arg_node, got, bound, tv)
                tset(mapping, tv, bound)
            else:
                tset(mapping, tv, got)
            return
        if _type_kind(want) == "class" and tget(want, "optional") and _has_typevar(tacc(want, "elem")):
            # Issue #412: a `T | None` parameter binds T from an optional
            # argument's element or from a plain argument; a bare None binds
            # nothing (another argument, or the bound, decides T).
            if _type_kind(got) == "none":
                return
            inner = tacc(got, "elem") if _type_kind(got) == "class" and tget(got, "optional") else got
            self._unify(inner, tacc(want, "elem"), mapping, node, arg_node)
            return
        if _type_kind(want) == "list" and tget(want, "tuple_var"):
            # `tuple[T, ...]` (issue #412) erases to the homogeneous list, so
            # the argument is a list and T binds from its element.
            if _type_kind(got) == "list":
                self._unify(tacc(got, "elem"), tacc(want, "elem"), mapping, node, arg_node)
                return
        if _type_kind(want) == "list" and _type_kind(got) == "list":
            self._unify(tacc(got, "elem"), tacc(want, "elem"), mapping, node, arg_node)
            return
        if _type_kind(want) == "dict" and _type_kind(got) == "dict":
            self._unify(tacc(got, "key"), tacc(want, "key"), mapping, node, arg_node)
            self._unify(tacc(got, "value"), tacc(want, "value"), mapping, node, arg_node)
            return
        if _type_kind(want) == "class" and tget(want, "tuple_template") is not None:
            # Issue #412: a tuple over a TypeVar binds the TypeVars from the
            # argument tuple's fields, one field for one template field.
            fields = tacc(want, "tuple_template")
            got_fields = self._tuple_fields_of(got)
            if got_fields is None or len(got_fields) != len(fields):
                self.fail(arg_node, "PS1003", f"argument is not a tuple for {_show(want)}")
                return
            for got_field, want_field in zip(got_fields, fields, strict=True):
                self._unify(got_field, want_field, mapping, node, arg_node)
            return
        if _type_kind(want) == "func" and _type_kind(got) == "func":
            for got_param, want_param in zip(tacc(got, "params"), tacc(want, "params"), strict=False):
                self._unify(got_param, want_param, mapping, node, arg_node)
            self._unify(tacc(got, "return"), tacc(want, "return"), mapping, node, arg_node)
            return
        if (
            _type_kind(want) == "class"
            and _type_kind(got) == "class"
            and tacc(got, "name") == tacc(want, "name")
            and (tget(want, "elem") is not None and not isinstance(tget(want, "elem"), (str, int, bool, list)))
            and (tget(got, "elem") is not None and not isinstance(tget(got, "elem"), (str, int, bool, list)))
        ):
            self._unify(tacc(got, "elem"), tacc(want, "elem"), mapping, node, arg_node)
            return
        if (
            _type_kind(want) == "class"
            and tget(want, "iterator_template") is not None
            and (
                (_type_kind(got) == "iter" and tget(got, "elem") is not None)
                or (
                    _type_kind(got) == "class"
                    and (tget(got, "elem") is not None and not isinstance(tget(got, "elem"), (str, int, bool, list)))
                    and tget(self.classes.get(tacc(got, "name"), {}), "iterator")
                )
            )
        ):
            # The `Iterator[T]` template (issue #1432): the argument is a
            # concrete cursor, so the TypeVar binds from the cursor's
            # element, exactly like the concrete `Iterator[int]` case.
            self._unify(tacc(got, "elem"), tacc(want, "elem"), mapping, node, arg_node)
            return
        self._expect(arg_node, got, want, node.func.id if isinstance(node.func, ast.Name) else "call")

    def _fill_generic_args(
        self,
        node: ast.Call,
        params: list[dict[str, Any]],
        mapping: dict[str, dict[str, Any]],
        what: str,
    ) -> list[dict[str, Any]]:
        """`_fill_args` for a signature with TypeVar placeholders: each
        argument lowers once; placeholder parameters unify their declared
        TypeVars against the argument type instead of expecting it."""
        self._expand_kwdisplay(node)
        if any(kw.arg is None for kw in node.keywords):
            self.fail(node, "PS2002", kwargs_call_note())
        node.args = self._expand_starred(node)
        var_index = next((index for index, param in enumerate(params) if tget(param, "vararg")), None)
        ordinary = params if var_index is None else params[:var_index]
        if var_index is None and len(node.args) > len(params):
            self.fail(node, "PS1003", f"{what} expects {len(params)} argument(s)")
        if var_index is not None and len(node.args) < len(ordinary):
            self.fail(node, "PS1003", f"{what} expects {len(ordinary)} argument(s)")
        slots: list[dict[str, Any] | None] = [None] * len(params)
        names = [tacc(param, "name") for param in params]
        limit = len(node.args) if var_index is None else min(len(node.args), len(ordinary))
        for index in range(limit):
            tset(slots, index, self._generic_arg(node.args[index], params[index], mapping, node))
        seen = {tacc(param, "name") for param, slot in zip(params, slots, strict=True) if slot is not None}
        for kw in node.keywords:
            if kw.arg in seen:
                self.fail(node, "PS1003", f"{what} gets {kw.arg} twice")
            if kw.arg not in names:
                self.fail(node, "PS1003", f"{what} does not take {kw.arg}")
            index = names.index(kw.arg)
            seen.add(kw.arg)
            tset(slots, index, self._generic_arg(kw.value, params[index], mapping, node))
        args: list[dict[str, Any]] = []
        for index, param in enumerate(params):
            if tget(param, "vararg"):
                continue
            got = slots[index]
            if got is None:
                if not thas(param, "default") and not thas(param, "factory"):
                    self.fail(node, "PS1003", f"{what} misses {tacc(param, 'name')}")
                if thas(param, "factory"):
                    # The per-instance default (issue #1279).
                    got = self._factory_default(tacc(param, "factory"), tacc(param, "type"), node)
                else:
                    got = tacc(param, "default")
                    if tget(param, "optdefault"):
                        got = self._opt_box(got, tacc(param, "type"), span_of(node, self.filename))
            want = self._subst(tacc(param, "type"), mapping, node)
            if tget(want, "optional") and not _has_typevar(want) and not tget(tacc(got, "type"), "optional"):
                # A plain value or None for a `T | None` parameter boxes into
                # the concrete optional once T is bound (issue #412).
                got = self._opt_box(got, want, span_of(node, self.filename))
            if (
                not _has_typevar(want)
                and not types_equal(tacc(got, "type"), want)
                and not self._accepts_phantom(want, tacc(got, "type"))
            ):
                self.fail(node, "PS1003", f"argument {tacc(param, 'name')} of {what} has the wrong type")
            args.append(got)
        if var_index is not None:
            varparam = params[var_index]
            elem = tacc(tacc(varparam, "type"), "elem")
            elems = []
            for arg_node in node.args[len(ordinary) :]:
                value = self._expr(arg_node)
                self._unify(tacc(value, "type"), elem, mapping, node, arg_node)
                elems.append(value)
            var_type = self._subst(tacc(varparam, "type"), mapping, node)
            args.append(
                _ir.list_lit(
                    [dict_to_node(e) for e in elems], _mk_type(var_type), _mk_span(span_of(node, self.filename))
                )
            )
        return args

    def _re_opt_match(
        self,
        node: ast.Call,
        span: dict[str, Any],
        attr: str,
        args: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """`re.search`/`re.match`/`re.fullmatch` -> the tagged `Match | None`.

        Two engine runs like `os.getenv`: a bool probe, then the make call
        fills the cell only when the probe hit.
        """
        if args is None:
            params = [
                {"name": "pattern", "type": _t_leaf("str")},
                {"name": "string", "type": _t_leaf("str")},
                {
                    "name": "flags",
                    "type": _t_leaf("int"),
                    "default": _const_int(0, span),
                },
            ]
            args = self._fill_args(node, params, f"re.{attr}")
        opt_t = self._opt_type(_t_class("Match"), node)
        res = self._opt_box(None, opt_t, span)
        dest = tacc(res, "id")
        hit = self._abi_call("re", f"{attr}.hit", args, _t_leaf("bool"), f"ps_re_{attr}_hit", span)
        made = self._abi_call("re", f"{attr}.make", args, tacc(opt_t, "elem"), f"ps_re_{attr}_make", span)
        tag = _ir.setattr_stmt(
            dict_to_node(_name(dest, opt_t, span)), "_tag", dict_to_node(_const_bool(True, span)), _mk_span(span)
        )
        val = _ir.setattr_stmt(dict_to_node(_name(dest, opt_t, span)), "_val", dict_to_node(made), _mk_span(span))
        self.prelude.append(_ir.if_stmt(dict_to_node(hit), [dict_to_node(tag), dict_to_node(val)], [], _mk_span(span)))
        return res

    def _re_subn(
        self,
        node: ast.Call,
        span: dict[str, Any],
        args: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """`re.subn`/`Pattern.subn` -> the (new text, count) tuple class."""
        if args is None:
            zero = _const_int(0, span)
            params = [
                {"name": "pattern", "type": _t_leaf("str")},
                {"name": "repl", "type": _t_leaf("str")},
                {"name": "string", "type": _t_leaf("str")},
                {"name": "count", "type": _t_leaf("int"), "default": zero},
                {"name": "flags", "type": _t_leaf("int"), "default": zero},
            ]
            args = self._fill_args(node, params, "re.subn")
        tup = self._tuple_type([_t_leaf("str"), _t_leaf("int")], node)
        return self._abi_call("re", "subn", args, tup, "ps_re_subn", span)

    def _re_finditer(
        self,
        node: ast.Call,
        span: dict[str, Any],
        args: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """`re.finditer`/`Pattern.finditer` -> the materialized match list.

        CPython's iterator is lazy, but laziness is not observable over a
        finite string: the eager scan produces the same sequence, so the
        lowering types the result as `list[Match]` the way `range` reads
        as a materialized list.
        """
        if args is None:
            params = [
                {"name": "pattern", "type": _t_leaf("str")},
                {"name": "string", "type": _t_leaf("str")},
                {
                    "name": "flags",
                    "type": _t_leaf("int"),
                    "default": _const_int(0, span),
                },
            ]
            args = self._fill_args(node, params, "re.finditer")
        ret = _t_list(_t_class("Match"))
        return self._abi_call("re", "finditer", args, ret, "ps_re_finditer", span)

    def _group_tuple(self, node: ast.AST, pattern: ast.expr | None) -> tuple[dict[str, Any], str | None]:
        text = self._pattern_literal(pattern) if pattern is not None else None
        groups = _capturing_groups(text) if text is not None else 0
        if groups > 4:
            self.fail(node, "PS2002", "re.findall with more than four capturing groups is not lowered")
        if groups >= 2:
            elem = self._tuple_type([_t_leaf("str") for _ in range(groups)], node)
            return _t_list(elem), "ps_re_findall_groups"
        return _t_list(_t_leaf("str")), None

    def _pattern_literal(self, node: ast.expr) -> str | None:
        direct = _const_text(node)
        if direct is not None:
            return direct
        if not isinstance(node, ast.Call) or not node.args:
            return None
        func = node.func
        if isinstance(func, ast.Name):
            binding = self.bindings.get(func.id)
            if binding is not None and binding.kind == "func" and binding.module == "re" and binding.attr == "compile":
                return _const_text(node.args[0])
            return None
        if isinstance(func, ast.Attribute):
            resolved = self._resolve_module(func)
            if resolved is not None and resolved[1] == "re" and resolved[2] == "compile":
                return _const_text(node.args[0])
        return None

    def _str_of_opt(self, node: ast.expr, arg: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """`str(opt)`: "None" when the tag is clear, str(_val) when set."""
        printed = self._opt_print(arg, node, span)
        if printed is not None:
            return printed
        out = self._temp("stropt")
        tset(self.locals, out, _t_leaf("str"))
        elem = tacc(tacc(arg, "type"), "elem")
        value = _attr(arg, "_val", elem, span)
        tagged_str: dict[str, Any] | None = None
        if _type_kind(elem) == "class":
            tagged_str = self._dunder_call(node, value, "__str__", [], span)
            if tagged_str is None:
                tagged_str = self._dunder_call(node, value, "__repr__", [], span)
            if tagged_str is None:
                self.fail(node, "PS2003", "str is not lowered for this optional element type")
        else:
            tagged_str = _ir.call(
                _ir.builtin("str"), [dict_to_node(value)], _ir.t_leaf("str"), _mk_span(span), "", "", -1
            )
        self.prelude.append(
            _ir.if_stmt(
                dict_to_node(_attr(arg, "_tag", _t_leaf("bool"), span)),
                [dict_to_node(_assign(out, tagged_str, span))],
                [dict_to_node(_assign(out, _const_str("None", span), span))],
                _mk_span(span),
            )
        )
        return _name(out, _t_leaf("str"), span)

    def _exc_construct(self, node: ast.Call, name: str, span: dict[str, Any]) -> dict[str, Any]:
        """An exception constructor as a value (issue #1750).

        The record is built eagerly in the same shape the raise emission
        makes, so the value stores, returns, and re-raises through the
        reraise path with its identity intact. One scalar argument is the
        message, stringified the way the raise site stringifies it; the
        zero-argument form carries no message. Multi-argument construction
        (CPython's tuple repr) and non-scalar arguments fence.
        """
        if node.keywords:
            self.fail(node, "PS2003", f"{name} keyword arguments are not lowered")
        group = name in {"ExceptionGroup", "BaseExceptionGroup"}
        if group:
            # `ExceptionGroup(msg, errs)` is the two-argument special case:
            # the sub-exception list rides the excmake payload and the
            # runtime copies it into the record, so a caught group's str is
            # "msg (N sub-exceptions)" and the value re-raises whole.
            if len(node.args) != 2:
                self.fail(node, "PS2003", f"{name} takes a message and a list of exceptions")
            msg_arg = self._expr(node.args[0])
            if _node_type_kind(msg_arg) != "str":
                self.fail(node, "PS2003", f"{name} message is a str")
            items = self._expr(node.args[1])
            it = tacc(items, "type")
            if _type_kind(it) != "list" or _type_kind(tget(it, "elem", {})) != "exc":
                self.fail(node, "PS2003", f"{name} wraps a list of exceptions")
            code = EXCEPTIONS.get(name, RESERVED_EXCEPTIONS.get(name, -1))
            exc_type = _mk_type({"kind": "exc"})
            return _ir.excmake(
                name,
                _mk_span(span),
                code,
                dict_to_node(msg_arg),
                dict_to_type(exc_type),
                dict_to_node(items),
            )
        if len(node.args) > 1:
            self.fail(node, "PS2003", f"{name} with several arguments is not lowered")
        message: dict[str, Any] | None = None
        if node.args:
            arg = self._expr(node.args[0])
            kind = _node_type_kind(arg)
            if kind == "bool":
                message = _builtin_call("str", [arg], {"kind": "str"}, span)
            elif kind in {"str", "int", "float"}:
                message = self._as_str(arg, node)
            else:
                self.fail(node, "PS2003", "exception argument is a scalar")
        code = EXCEPTIONS.get(name, RESERVED_EXCEPTIONS.get(name, -1))
        exc_type = _mk_type({"kind": "exc"})
        return _ir.excmake(name, _mk_span(span), code, dict_to_node(message), dict_to_type(exc_type))

    def _user_exc_construct(
        self, node: ast.Call, resolved: str, info: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        """A user exception class constructor as a value (issue #1750).

        The same pairing the raise emission spells: the record is made
        eagerly with the class instance as its payload, so the value
        re-raises through the generalized reraise with identity intact and
        the custom fields read through the payload (issue #448). The static
        type names the class in the exc kind, the way the handler binding
        does, so attribute reads route to the payload path. The message
        rules mirror the raise site: a chained `super().__init__(msg)`
        message wins, a class without its own `__init__` stringifies the
        single scalar argument, and a class whose `__init__` does not chain
        carries no message (divergence 9).
        """
        if node.keywords:
            self.fail(node, "PS2003", f"{resolved} keyword arguments are not lowered")
        init = tget(tacc(info, "methods"), "__init__")
        chained_node = self._exc_chain_message(resolved, info, list(node.args))
        message: dict[str, Any] | None = None
        if chained_node is not None:
            chained = self._expr(chained_node, {"kind": "str"})
            if _node_type_kind(chained) == "str":
                message = chained
        elif init is None and node.args:
            if len(node.args) > 1:
                self.fail(node, "PS2003", "exception takes one scalar argument")
            expr = self._expr(node.args[0])
            if _node_type_kind(expr) == "bool":
                message = _builtin_call("str", [expr], {"kind": "str"}, span)
            elif _node_type_kind(expr) in {"str", "int", "float"}:
                message = self._as_str(expr, node)
            else:
                self.fail(node, "PS2003", "exception argument is a scalar")
        args: list[dict[str, Any]] = []
        if init is not None:
            params = [param for param in init[0] if tacc(param, "name") != "self"]
            if node.args or any(not thas(param, "default") for param in params):
                args = self._fill_args(node, params, resolved)
        exc_type = {"kind": "exc", "name": resolved}
        made = _ir.excmake(
            resolved, _mk_span(span), tacc(info, "exc_code"), dict_to_node(message), dict_to_type(exc_type)
        )
        tset(made, "payload", self._exc_instance(resolved, span, args if init is not None else None))
        return made

    def _abi_call(
        self,
        module: str,
        name: str,
        args: list[dict[str, Any]],
        typ: dict[str, Any],
        symbol: str,
        span: dict[str, Any],
    ) -> dict[str, Any]:
        # The mobile guard lives in the one funnel every lowered runtime
        # call passes through: the fixed lane used to guard per-spec, but
        # the generated rows (#2232) reach their symbols only here, so a
        # rowed os.system on a mobile target linked an undefined symbol
        # instead of fencing. The symbol table is the whole truth - a call
        # naming an excluded symbol cannot link, whatever the surface.
        if is_mobile_target_name(self.target):
            from pyscriptc.mobile import MOBILE_EXCLUDED_SYMBOLS, mobile_fence_hint

            surface = MOBILE_EXCLUDED_SYMBOLS.get(symbol)
            if surface is not None:
                hint = mobile_fence_hint(surface)
                assert hint is not None
                raise Fence("PS2001", f"{symbol} is not lowered on a mobile target: {hint}", span, self.function)
        return _ir.call(
            _ir.module_callee(module, name),
            [dict_to_node(arg) for arg in args],
            _mk_type(typ),
            _mk_span(span),
            symbol,
            "",
            -1,
        )

    def _str_constructor_slots(
        self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None
    ) -> dict[str, Any]:
        """The str constructor's object/encoding/errors slot layout.

        CPython evaluates positional arguments first and keyword values in
        their written order. The object value is pinned where it is read: a
        later keyword expression may rebind the name it came from. Encoding
        and errors only select the decode lane, so the lowered surface keeps
        them compile-time constant exactly like `bytes.decode`.
        """

        names = ["object", "encoding", "errors"]
        slots: list[ast.expr | None] = [None, None, None]
        if len(node.args) > 3:
            self.fail(node, "PS2003", "str takes at most 3 arguments")
        for index, arg in enumerate(node.args):
            tset(slots, index, arg)
        for keyword in node.keywords:
            if keyword.arg is None:
                self.fail(node, "PS2002", "str **kwargs are not lowered")
            if keyword.arg not in names:
                self.fail(node, "PS2003", f"str has no keyword '{keyword.arg}'")
            pos = names.index(str(keyword.arg))
            if slots[pos] is not None:
                self.fail(node, "PS2003", f"str got multiple values for argument '{keyword.arg}'")
            tset(slots, pos, keyword.value)

        memoryview_str_decode = False
        if slots[0] is not None and (slots[1] is not None or slots[2] is not None):
            candidate = slots[0]
            if (
                isinstance(candidate, ast.Call)
                and isinstance(candidate.func, ast.Name)
                and candidate.func.id == "memoryview"
            ):
                # `str(memoryview(data), encoding/errors)` decodes the
                # contiguous input exactly once. When the view object is never
                # exposed, erasing the constructor reuses the byte-input decode
                # lane with no user-visible effect for the sources this lane
                # accepts.
                if len(candidate.args) != 1 or candidate.keywords:
                    self.fail(
                        node,
                        "PS2002",
                        "memoryview str decoding inputs are lowered for one bytes or bytearray source",
                    )
                slots[0] = candidate.args[0]
                memoryview_str_decode = True

        values: list[dict[str, Any] | None] = [None, None, None]
        for index in range(len(node.args)):
            arg_node = slots[index]
            assert arg_node is not None
            value = self._expr(arg_node)
            if index == 0:
                value = self._pin_strict(value, self.prelude, span)
            tset(values, index, value)
        for keyword in node.keywords:
            pos = names.index(str(keyword.arg))
            keyword_node = slots[pos]
            assert keyword_node is not None
            value = self._expr(keyword_node)
            if pos == 0:
                value = self._pin_strict(value, self.prelude, span)
            tset(values, pos, value)

        obj = values[0]
        decoding = values[1] is not None or values[2] is not None
        if obj is None:
            # With no object CPython only type-checks encoding/errors; their
            # values never enter a decode, so every str-valued spelling is
            # the empty string.
            for index, label in ((1, "encoding"), (2, "errors")):
                if values[index] is not None and _node_type_kind(values[index]) != "str":
                    self.fail(node, "PS1003", f"str {label} is str")
            return _ir.const_node(_ir.P_STR, "", _ir.t_leaf("str"), _mk_span(span))
        if not decoding:
            obj_ref = ast.Name(id=str(tacc(obj, "id")), ctx=ast.Load())
            rewritten = ast.copy_location(
                ast.Call(func=ast.Name(id="str", ctx=ast.Load()), args=[obj_ref], keywords=[]), node
            )
            ast.fix_missing_locations(rewritten)
            return self._expr(rewritten, expect)

        if memoryview_str_decode and _node_type_kind(obj) not in {"bytes", "bytearray"}:
            self.fail(node, "PS2002", "memoryview str decoding inputs are lowered for bytes or bytearray sources")
        if _node_type_kind(obj) not in {"bytes", "bytearray"}:
            self.fail(node, "PS2003", "str decoding takes a bytes or bytearray object")
        encoding = values[1]
        errors = values[2]
        if encoding is not None:
            if _node_type_kind(encoding) != "str":
                self.fail(node, "PS1003", "str encoding is str")
            enc_value = str(tget(encoding, "value", ""))
            normalized = enc_value.lower().replace("-", "").replace("_", "")
            if tacc(encoding, "kind") != "const" or normalized not in {
                "utf8",
                "latin1",
                "iso88591",
                "ascii",
                "usascii",
            }:
                self.fail(node, "PS2003", "str decoding lowers the utf-8, latin-1 and ascii encodings only")
        else:
            enc_value = "utf-8"
        if errors is not None:
            if _node_type_kind(errors) != "str":
                self.fail(node, "PS1003", "str errors is str")
            if tacc(errors, "kind") != "const" or str(tget(errors, "value", "")) != "strict":
                self.fail(node, "PS2003", "str decoding lowers the strict error policy only")

        obj_ref = ast.Name(id=str(tacc(obj, "id")), ctx=ast.Load())
        decoder = ast.Attribute(value=obj_ref, attr="decode", ctx=ast.Load())
        rewritten = ast.copy_location(ast.Call(func=decoder, args=[ast.Constant(value=enc_value)], keywords=[]), node)
        ast.fix_missing_locations(rewritten)
        return self._expr(rewritten, expect)

    def _reject_keywords(self, node: ast.Call) -> None:
        if node.keywords:
            self.fail(node, "PS2003", "keyword arguments are not lowered")

    def _reject_starred_kwargs(self, node: ast.Call) -> None:
        """Refuse a `**kwargs` spread in a call that names its own slots.

        An FFI call fills its slots from the manifest's signature, so a
        spread carries no name the compiler can place (issue #1343).
        """
        for kw in node.keywords:
            if kw.arg is None:
                self.fail(node, "PS2002", "a keyword spread is not lowered in an FFI call")

    def _fill_args(self, node: ast.Call, params: list[dict[str, Any]], what: str) -> list[dict[str, Any]]:
        self._expand_kwdisplay(node)
        node.args = self._expand_starred(node)
        if any(isinstance(arg, ast.Starred) for arg in node.args):
            return self._fill_list_splat(node, params, what)
        if any(kw.arg is None for kw in node.keywords):
            return self._fill_dict_splat(node, params, what)
        var_index = next(
            (index for index, param in enumerate(params) if tget(param, "vararg") or tget(param, "kwarg")), None
        )
        if var_index is not None:
            return self._fill_varargs(node, params, var_index, what)
        kwonly_start = next((index for index, param in enumerate(params) if tget(param, "kwonly")), len(params))
        positional = params[:kwonly_start]
        if len(node.args) > len(positional):
            self.fail(node, "PS1003", f"{what} expects {len(positional)} argument(s)")
        slots: list[dict[str, Any] | None] = [None] * len(params)
        names = [tacc(param, "name") for param in params]
        pos_names = [tacc(param, "name") for param in positional]
        for index, arg_node in enumerate(node.args):
            boundary = len(self.prelude)
            tset(slots, index, self._expr(arg_node, tacc(params[index], "type")))
            if len(self.prelude) > boundary:
                self._pin_prior_args(slots, list(range(index)), boundary, span_of(node, self.filename))
        order = list(range(len(node.args)))
        seen: set[str] = set()
        for kw in node.keywords:
            assert kw.arg is not None
            if kw.arg in pos_names:
                index = names.index(kw.arg)
                if tget(params[index], "posonly"):
                    self.fail(kw, "PS2003", f"{what} got {kw.arg} as a keyword for a positional-only parameter")
                if index < len(node.args) or kw.arg in seen:
                    self.fail(kw, "PS2003", f"{kw.arg} given more than once")
                seen.add(kw.arg)
                boundary = len(self.prelude)
                tset(slots, index, self._expr(kw.value, tacc(params[index], "type")))
                if len(self.prelude) > boundary:
                    self._pin_prior_args(slots, order, boundary, span_of(node, self.filename))
                order.append(index)
            elif kw.arg in names:
                index = names.index(kw.arg)
                if kw.arg in seen:
                    self.fail(kw, "PS2003", f"{kw.arg} given more than once")
                seen.add(kw.arg)
                boundary = len(self.prelude)
                tset(slots, index, self._expr(kw.value, tacc(params[index], "type")))
                if len(self.prelude) > boundary:
                    self._pin_prior_args(slots, order, boundary, span_of(node, self.filename))
                order.append(index)
            else:
                self.fail(kw, "PS2003", f"unexpected keyword argument {kw.arg}")
        if order != sorted(order):
            self._pin_arg_order(slots, order, span_of(node, self.filename))
        args: list[dict[str, Any]] = []
        for index, param in enumerate(params):
            got = slots[index]
            if got is None:
                if not thas(param, "default") and not thas(param, "factory"):
                    self.fail(node, "PS1003", f"{what} expects {len(params)} argument(s)")
                if _maybe_node_kind(tget(param, "default", {})) == "tuple-default":
                    got = tacc(param, "default")
                    got = _replay_tuple_default(self, got, span_of(node, self.filename), node)
                    self._expect(node, tacc(got, "type"), tacc(param, "type"), tacc(param, "name"))
                elif thas(param, "factory"):
                    # The per-instance default (issue #1279): the
                    # construction site that omits the argument calls the
                    # factory, so every instance gets its own value.
                    got = self._factory_default(tacc(param, "factory"), tacc(param, "type"), node)
                elif tget(param, "optdefault"):
                    got = tacc(param, "default")
                    got = self._opt_box(
                        None if _node_type_kind(got) == "none" else got,
                        tacc(param, "type"),
                        tget(got, "span", span_of(node, self.filename)),
                    )
                else:
                    got = tacc(param, "default")
            if (
                not types_equal(tacc(got, "type"), tacc(param, "type"))
                and not self._accepts_protocol(tacc(param, "type"), tacc(got, "type"))
                and not self._accepts_nominal(tacc(param, "type"), tacc(got, "type"))
                and not self._accepts_phantom(tacc(param, "type"), tacc(got, "type"))
            ):
                self.fail(node, "PS1003", f"argument {tacc(param, 'name')} of {what} has the wrong type")
            if self._needs_frame_copy(tacc(param, "type"), tacc(got, "type")):
                # The caller needs the frame-specialized copy (issue #441);
                # `_frame_call` lowers the whole call against it.
                return None
            args.append(got)
        return args

    def _needs_frame_copy(self, want: dict[str, Any], got: dict[str, Any]) -> bool:
        """True when a generator frame flows into an iterator-cursor slot.

        `_accepts_protocol` proves the frame's element against the
        annotation, but the callee's own slot still carries the synthetic
        `iter_` cursor layout ({seq, idx}): a frame pointer read as that
        record dereferences the frame's fields as a list cell and
        segfaults. Instead of the mismatched layout the callee gets a
        frame-specialized copy (`_frame_call`): its parameter type is the
        frame, so the body's `for`/`next()` dispatch on the frame's real
        `__iter__`/`__next__` methods. A frame bound to a local keeps the
        frame type already (`_narrows_to_generator`), and a same-type
        argument (the specialized copy's own call sites) passes through.

        The callable shape (G3b, issue #442) is the same crossing one
        level up: a `Callable[..., Iterator[T]]` parameter receives a
        frame-returning callable, and the callee's body calls it, so the
        frame the call produces lands in the callee's own iterator slot.
        The copy's parameter keeps the frame-returning callable type, so
        the call inside the copy answers the frame.
        """
        if _type_kind(want) == "func" and _type_kind(got) == "func":
            return self._needs_callable_frame_copy(want, got)
        want_name = tget(want, "name") if _type_kind(want) == "class" else None
        got_name = tget(got, "name") if _type_kind(got) == "class" else None
        if not isinstance(got_name, str):
            return False
        # The iterator shell retype: the cursor the annotation names is the
        # shell type now, and the frame crossing is the same shape it was -
        # the callee must not read the frame through cursor expectations.
        want_is_cursor = _type_kind(want) == "iter"
        if not want_is_cursor and isinstance(want_name, str):
            want_is_cursor = bool(tget(self.classes.get(want_name, {}), "iterator"))
        if not want_is_cursor:
            return False
        if not got_name.startswith(("gen.", "coro.")):
            return False
        if tget(self.classes.get(got_name, {}), "coro") is None:
            return False
        return not types_equal(got, want)

    def _needs_callable_frame_copy(self, want: dict[str, Any], got: dict[str, Any]) -> bool:
        """True when a frame-returning callable crosses into a callable slot.

        The parameter's return annotation is the iterator cursor and the
        value hands back a generator frame: the callee's body calls the
        value, and the frame the call produces would land in the
        callee's iterator slot (the `{seq, idx}` cursor), so the frame
        needs the frame-specialized copy.
        """
        want_ret = tget(want, "return")
        got_ret = tget(got, "return")
        if (
            want_ret is None
            or got_ret is None
            or isinstance(want_ret, (str, int, bool))
            or isinstance(got_ret, (str, int, bool))
        ):
            return False
        if _type_kind(got_ret) != "class":
            return False
        want_name = tget(want_ret, "name") if _type_kind(want_ret) == "class" else None
        got_name = tget(got_ret, "name")
        if not isinstance(got_name, str):
            return False
        want_is_cursor = _type_kind(want_ret) == "iter"
        if not want_is_cursor and isinstance(want_name, str):
            want_is_cursor = bool(tget(self.classes.get(want_name, {}), "iterator"))
        if not want_is_cursor:
            return False
        if not got_name.startswith(("gen.", "coro.")):
            return False
        if tget(self.classes.get(got_name, {}), "coro") is None:
            return False
        return not types_equal(got_ret, want_ret)

    def _frame_call(
        self,
        node: ast.Call,
        span: dict[str, Any],
        name: str,
        params: list[dict[str, Any]],
        ret: dict[str, Any],
    ) -> dict[str, Any]:
        """A call whose generator-frame argument crossed into an iterator-
        shaped parameter: lower to the callee's frame-specialized copy.

        The copy is one concrete function per (callee, slot, frame type),
        queued for the module driver the way a TypeVar instantiation is.
        Its parameter type is the frame, so the copied body sees the
        frame's own `__iter__`/`__next__` methods where the original body
        saw the cursor. Every other parameter keeps the original type.
        """
        fn = self.module_fns.get(name)
        if fn is None:
            self.fail(
                node,
                "PS2002",
                f"a generator frame as {name} argument is not lowered yet: the parameter keeps the "
                "cursor layout and the frame cannot cross the call boundary (bind it to a local)",
            )
        node.args = self._expand_starred(node)
        if node.keywords:
            self.fail(node, "PS2002", "keyword arguments on a frame-parameter call are not lowered")
        frame_slot: int | None = None
        frame_t: dict[str, Any] | None = None
        # Every argument lowers without the iterator expect: the expect
        # would stamp the cursor type onto the frame argument's value
        # record, and the frame keeps its own type.
        args: list[dict[str, Any]] = []
        for index, arg_node in enumerate(node.args):
            value = self._expr(arg_node)
            if (
                frame_slot is None
                and index < len(params)
                and self._needs_frame_copy(tacc(params[index], "type"), tacc(value, "type"))
            ):
                frame_slot, frame_t = index, tacc(value, "type")
                # The callable crossing (G3b, issue #442): the copy's
                # parameter is the frame-returning callable itself, not the
                # frame, so the copied body's call answers the frame.
                if _type_kind(tacc(value, "type")) == "func":
                    frame_t = tacc(value, "type")
            args.append(value)
        if frame_slot is None or frame_t is None:
            # Another call site of this callee specialized it first; the
            # earlier copy satisfies this call.
            return _ir.call(
                _ir.function_callee(self._ir_name(name)),
                [dict_to_node(arg) for arg in args],
                _mk_type(ret),
                _mk_span(span),
                "",
                "",
                -1,
            )
        key = (name, frame_slot, type_key(frame_t))
        emit = self.frame_fns.get(key)
        if emit is None:
            emit = f"{name}.{_type_slug(frame_t)}"
            tset(self.frame_fns, key, emit)
            self.frame_queue.append((fn, emit, frame_slot, copy.deepcopy(frame_t)))
        # The copy hands the frame back (G3b, issue #442): the call site's
        # value is the frame, not the annotation's cursor, so the call
        # answers the frame's type.
        call_ret = self._callable_frame_return(frame_t, ret) if _type_kind(frame_t) == "func" else ret
        return _ir.call(
            _ir.function_callee(emit),
            [dict_to_node(arg) for arg in args],
            _mk_type(call_ret),
            _mk_span(span),
            "",
            "",
            -1,
        )

    def _factory_default(self, marker: dict[str, Any], typ: dict[str, Any], node: ast.Call) -> dict[str, Any]:
        """The value one factory-default marker produces at this construction
        site.

        A container factory builds the empty container of the field's
        type (`list()` is the fresh list, `set()` the fresh set); a
        callable factory lowers to a call of the callable value with no
        arguments, so the result is per construction exactly as CPython's
        `default_factory` is per `__init__` call.
        """
        span = span_of(node, self.filename)
        ctor = tget(marker, "class_ctor")
        if isinstance(ctor, str):
            # `default_factory=ClassName` (issue #452): the factory is a
            # class, so the construction site replays the zero-argument
            # construction of that class. The class's own constructor
            # defaults fill the omitted arguments, the same rule every
            # construction site follows.
            return self._construct(ast.Call(func=ast.Name(id=ctor, ctx=ast.Load()), args=[], keywords=[]), span, ctor)
        name = container_factory(marker)
        if name == "list":
            elem = tget(typ, "elem")
            if elem is None or _type_kind(typ) != "list" or tget(typ, "set"):
                self.fail(node, "PS1003", f"default_factory=list needs a list annotation, got {_show(typ)}")
            return _list_node([], typ, span)
        if name == "set":
            elem = tget(typ, "elem")
            if elem is None or _type_kind(typ) != "list" or not tget(typ, "set"):
                self.fail(node, "PS1003", f"default_factory=set needs a set annotation, got {_show(typ)}")
            return _list_node([], typ, span)
        if name == "dict":
            if _type_kind(typ) != "dict":
                self.fail(node, "PS1003", f"default_factory=dict needs a dict annotation, got {_show(typ)}")
            return _dict_node([], typ, span)
        value = factory_value(marker)
        if value is None:
            self.fail(node, "PS2002", "the factory default carries no factory")
        if _type_kind(_node_type(value)) != "func":
            self.fail(node, "PS2002", "the factory default is not a callable")
        return _ir.call(
            _ir.value_callee(dict_to_node(value)),
            [],
            _mk_type(tacc(_node_type(value), "return")),
            _mk_span(span),
            "",
            "",
            -1,
        )

    def _pin_prior_args(
        self,
        slots: list[dict[str, Any] | None],
        indices: list[int],
        boundary: int,
        span: dict[str, Any],
    ) -> None:
        """Materialize earlier arguments before a later argument's prelude.

        Python evaluates call arguments left to right. A lowering prelude is
        the executable part of the argument being lowered now, so every
        earlier nontrivial argument must become a temporary before that
        prelude; leaving it inline would evaluate its embedded calls only
        after the later prelude has already run.
        """
        at = boundary
        for index in indices:
            value = slots[index]
            if value is None or _node_kind(value) in {"const", "name"}:
                continue
            temp = self._temp("argorder")
            tset(self.locals, temp, tacc(value, "type"))
            self.prelude.insert(at, _assign(temp, value, span))
            at += 1
            tset(slots, index, _name(temp, tacc(value, "type"), span))

    def _pin_arg_order(self, slots: list[dict[str, Any] | None], order: list[int], span: dict[str, Any]) -> None:
        """Keyword arguments written out of parameter order still evaluate left to right.

        The call lists its arguments in parameter order, so each written
        argument that is not a constant or a name goes into a temp, in the
        order the source wrote them.
        """
        for index in order:
            value = slots[index]
            assert value is not None
            if _node_kind(value) in {"const", "name"}:
                continue
            temp = self._temp("arg")
            tset(self.locals, temp, tacc(value, "type"))
            self.prelude.append(_assign(temp, value, span))
            tset(slots, index, _name(temp, tacc(value, "type"), span))

    def _expand_starred(self, node: ast.Call) -> list[ast.expr]:
        """Positional arguments with statically-lengthed starred operands
        expanded in place: `f(*[1, 2])` and `f(*(1, 2))` fill the known
        signature positionally, so arity mismatches stay PS1003 count
        errors.

        A starred operand whose length the compiler cannot see (a bound
        list name, a call result) keeps the PS2002 fence: the callee is
        static, so the frame slots are fixed and nothing replays a
        runtime-length tail into them.
        """
        if not any(isinstance(arg, ast.Starred) for arg in node.args):
            return node.args
        expanded: list[ast.expr] = []
        for arg in node.args:
            if not isinstance(arg, ast.Starred):
                expanded.append(arg)
                continue
            operand = arg.value
            display = isinstance(operand, (ast.List, ast.Tuple)) and not any(
                isinstance(elt, ast.Starred) for elt in operand.elts
            )
            if not display:
                # A runtime-length operand (a bound list name, a call
                # result) stays in the argument list: `_fill_args` routes
                # the call to `_fill_list_splat`, which binds the static
                # parameter table against the runtime sequence the way
                # `_fill_dict_splat` binds it against a runtime dict.
                expanded.append(arg)
                continue
            expanded.extend(operand.elts)
        return expanded

    def _expand_kwdisplay(self, node: ast.Call) -> None:
        """A `**` operand that is a dict display with constant str keys
        forwards as explicit keyword arguments: `f(**{"a": 1})` binds the
        `a` parameter exactly like `f(a=1)`.

        The display is rewritten into `node.keywords` pairs before any fill
        path runs, so duplicates, unknown names, and missing parameters
        surface as the ordinary keyword-binding diagnostics. A `**` operand
        that is not a display (a name, a call) stays a spread keyword for
        `_fill_dict_splat`: a runtime dict carries no static key set, so the
        emitted program binds it against the callee's parameter table.
        """
        if not any(kw.arg is None for kw in node.keywords):
            return
        keywords: list[ast.keyword] = []
        for kw in node.keywords:
            if kw.arg is not None:
                keywords.append(kw)
                continue
            operand = kw.value
            display = isinstance(operand, ast.Dict) and not any(key is None for key in operand.keys)
            if not display:
                # A live dict operand is runtime binding input; `_fill_args`
                # routes it to `_fill_dict_splat` instead of expanding it here.
                keywords.append(kw)
                continue
            for key_node, val_node in zip(operand.keys, operand.values, strict=True):
                if not isinstance(key_node, ast.Constant) or not isinstance(key_node.value, str):
                    self.fail(key_node, "PS2002", kwargs_call_note())
                keywords.append(ast.keyword(arg=key_node.value, value=val_node))
        node.keywords = keywords

    def _materialize_param_default(self, param: dict[str, Any], span: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        """The materialized default for an omitted parameter, mirroring the
        fill logic: tuple defaults replay per site, factories run per
        omission, optional defaults box."""
        if _maybe_node_kind(tget(param, "default", {})) == "tuple-default":
            return _replay_tuple_default(self, tacc(param, "default"), span, node)
        if thas(param, "factory"):
            return self._factory_default(tacc(param, "factory"), tacc(param, "type"), node)
        got = tacc(param, "default")
        if tget(param, "optdefault"):
            return self._opt_box(
                None if _node_type_kind(got) == "none" else got,
                tacc(param, "type"),
                tget(got, "span", span),
            )
        return got

    def _fill_list_splat(self, node: ast.Call, params: list[dict[str, Any]], what: str) -> list[dict[str, Any]]:
        """Fill a call whose positional tail arrives in one runtime list.

        The compiler cannot know the sequence length, but it knows the
        callee's parameter table. The static prefix fills its slots, the
        spread evaluates once into a temporary, a runtime length check
        answers TypeError the way CPython's argument binding does, and
        each covered parameter reads its element at a static index. The
        supported shape is exact: no variadic parameters, no defaults
        under the spread, and no keyword naming a positional parameter -
        each of those makes the binding depend on the runtime length in
        ways the slice does not yet replay, so they keep the fence.
        """
        span = span_of(node, self.filename)
        stars = [index for index, arg in enumerate(node.args) if isinstance(arg, ast.Starred)]
        if len(stars) != 1:
            self.fail(node, "PS2002", "one positional spread is lowered in a call")
        star_index = stars[0]
        star_node = node.args[star_index]
        assert isinstance(star_node, ast.Starred)
        if any(tget(param, "kwarg") for param in params):
            self.fail(star_node, "PS2002", "a positional spread into keyword-variadic parameters is not lowered")
        vararg_index = next((index for index, param in enumerate(params) if tget(param, "vararg")), None)
        kwonly_start = next((index for index, param in enumerate(params) if tget(param, "kwonly")), len(params))
        fixed_end = vararg_index if vararg_index is not None else kwonly_start
        positional = params[:fixed_end]
        kwonly = params[kwonly_start:]
        vararg = params[vararg_index] if vararg_index is not None else None
        prefix = node.args[:star_index]
        if len(prefix) > len(positional):
            self.fail(node, "PS1003", f"{what} expects {len(positional)} argument(s)")
        pos_names = {tacc(param, "name") for param in positional}
        for kw in node.keywords:
            if kw.arg is None:
                self.fail(kw, "PS2002", "a keyword spread with a positional spread is not lowered")
            if kw.arg in pos_names:
                self.fail(kw, "PS2002", "a keyword over a positional parameter is not lowered in a starred call")
            if kw.arg not in {tacc(param, "name") for param in kwonly}:
                self.fail(kw, "PS2003", f"unexpected keyword argument {kw.arg}")
        covered = positional[len(prefix) :]
        # Required parameters are always a prefix of the covered slice -
        # Python syntax keeps a non-defaulted parameter from following a
        # defaulted one - so the binding splits into a required count the
        # spread must reach and a defaulted tail that binds conditionally.
        required_count = 0
        for param in covered:
            if thas(param, "default") or thas(param, "factory"):
                break
            required_count += 1
        # The prefix evaluates in source order before the spread: CPython
        # evaluates the arguments left to right, so the spread expression
        # is lowered after the prefix even though the length check and the
        # extraction emit ahead of the call.
        args: list[dict[str, Any] | None] = []
        for index, arg_node in enumerate(prefix):
            value = self._expr(arg_node, tacc(positional[index], "type"))
            if _node_kind(value) not in {"const", "name"}:
                # Pin the prefix in source order: the spread temporary and
                # the length check emit into the prelude, and a call node
                # left inline would evaluate after them no matter when it
                # lowered - the effect order would invert.
                temp = self._temp("arg")
                tset(self.locals, temp, tacc(value, "type"))
                self.prelude.append(_assign(temp, value, span))
                value = _name(temp, tacc(value, "type"), span)
            args.append(value)
        spread = self._expr(star_node.value)
        spread_t = tacc(spread, "type")
        tuple_class = None
        if _type_kind(spread_t) == "class" and tget(self.classes.get(str(tget(spread_t, "name")), {}), "tuple"):
            tuple_class = self.classes[str(tget(spread_t, "name"))]
        if _type_kind(spread_t) != "list" and tuple_class is None:
            self.fail(star_node, "PS2002", "a positional spread takes a list[T] or tuple[...]")
        elem_t = tacc(spread_t, "elem") if _type_kind(spread_t) == "list" else None
        if elem_t is not None:
            for param in covered:
                if not types_equal(elem_t, tacc(param, "type")):
                    self.fail(
                        star_node,
                        "PS1003",
                        f"the spread element type does not match parameter {tacc(param, 'name')} of {what}",
                    )
        spread_name = self._temp("spr")
        tset(self.locals, spread_name, spread_t)
        self.prelude.append(_assign(spread_name, spread, span))
        spread_ref = _name(spread_name, spread_t, span)

        def raise_type(message: dict[str, Any]) -> dict[str, Any]:
            return _ir.raise_stmt("TypeError", _mk_span(span), -1, dict_to_node(message))

        if tuple_class is not None:
            # A fixed-shape tuple carries its arity in the type: the binding
            # is static, so a mismatch is a compile-time type error exactly
            # the way a wrong-arity direct call is, and no element binds
            # conditionally.
            arity = len(tacc(tuple_class, "fields"))
            if vararg is not None:
                self.fail(star_node, "PS2002", "a tuple spread into variadic parameters is not lowered")
            if arity < required_count or arity > len(covered):
                self.fail(node, "PS1003", f"{what} expects {len(positional)} argument(s)")
            for position in range(len(covered)):
                param = covered[position]
                if position < arity:
                    field = tacc(tacc(tuple_class, "fields"), position)
                    element = _attr(spread_ref, f"_{position}", tacc(field, "type"), span)
                    if not types_equal(tacc(field, "type"), tacc(param, "type")) and not self._accepts_protocol(
                        tacc(param, "type"), tacc(field, "type")
                    ):
                        self.fail(
                            star_node,
                            "PS1003",
                            f"the spread element type does not match parameter {tacc(param, 'name')} of {what}",
                        )
                    args.append(element)
                else:
                    args.append(self._materialize_param_default(param, span, node))
            # The keyword fill below consumes `args` in parameter order, so
            # the static binding slots in exactly where the runtime one would.
            spread_len = None
            mismatches = []
            elem_t = None
        else:
            spread_len = _len_call(spread_ref, span)
        message = _const_str(f"{what}() argument count does not match the spread length", span)
        if tuple_class is not None:
            mismatches = []
        elif vararg is not None:
            # The variadic parameter takes the surplus, so only the
            # required-prefix shortfall is a TypeError.
            mismatches = [_compare("<", spread_len, _const_int(required_count, span), span)]
        elif required_count == len(covered):
            mismatches = [_compare("!=", spread_len, _const_int(len(covered), span), span)]
        else:
            # The spread may stop anywhere inside the defaulted tail: too
            # short for the required prefix or too long for the covered
            # slice is the TypeError, one check each.
            mismatches = [
                _compare("<", spread_len, _const_int(required_count, span), span),
                _compare(">", spread_len, _const_int(len(covered), span), span),
            ]
        for length_mismatch in mismatches:
            check = _ir.if_stmt(
                dict_to_node(length_mismatch),
                [dict_to_node(raise_type(message))],
                [],
                _mk_span(span),
            )
            self.prelude.append(check)
        for position in range(len(covered)) if tuple_class is None else []:
            param = covered[position]
            element = _item(spread_ref, _const_int(position, span), elem_t, span)
            if position < required_count:
                args.append(element)
                continue
            # A defaulted parameter binds conditionally on the runtime
            # length: the element when the spread reaches the position, the
            # default otherwise - CPython's binding rule, replayed under the
            # static type the parameter table fixes.
            temp = self._temp("spl")
            tset(self.locals, temp, tacc(param, "type"))
            default = self._materialize_param_default(param, span, node)
            take_element = _ir.if_stmt(
                dict_to_node(_compare(">", spread_len, _const_int(position, span), span)),
                [dict_to_node(_assign(temp, element, span))],
                [dict_to_node(_assign(temp, default, span))],
                _mk_span(span),
            )
            self.prelude.append(take_element)
            args.append(_name(temp, tacc(param, "type"), span))
        if vararg is not None:
            if not types_equal(elem_t, tacc(tacc(vararg, "type"), "elem")):
                self.fail(
                    star_node,
                    "PS1003",
                    f"the spread element type does not match the variadic parameter of {what}",
                )
            # The remainder is the slice past the covered positions, empty
            # when the spread stops inside them - CPython binds the fixed
            # parameters first and the variadic takes what is left.
            slice_node = ast.fix_missing_locations(
                ast.copy_location(
                    ast.Subscript(
                        value=ast.Name(id=spread_name, ctx=ast.Load()),
                        slice=ast.Slice(lower=ast.Constant(value=len(covered)), upper=None, step=None),
                        ctx=ast.Load(),
                    ),
                    star_node,
                )
            )
            rest = self._expr(slice_node)
            if not types_equal(tacc(rest, "type"), tacc(vararg, "type")):
                self.fail(star_node, "PS2002", "the variadic slice does not carry the parameter type")
            args.append(rest)
        kw_values: dict[str, dict[str, Any]] = {}
        for kw in node.keywords:
            target = next(param for param in kwonly if tacc(param, "name") == kw.arg)
            value = self._expr(kw.value, tacc(target, "type"))
            if not types_equal(tacc(value, "type"), tacc(target, "type")):
                self.fail(node, "PS1003", f"argument {kw.arg} of {what} has the wrong type")
            if _node_kind(value) not in {"const", "name"}:
                # Pin in evaluation order the way the prefix pins: the
                # keyword writes after the spread in CPython's order, and
                # an inline call node would evaluate at the call site.
                temp = self._temp("arg")
                tset(self.locals, temp, tacc(value, "type"))
                self.prelude.append(_assign(temp, value, span))
                value = _name(temp, tacc(value, "type"), span)
            kw_values[kw.arg] = value
        for param in kwonly:
            got = kw_values.get(tacc(param, "name"))
            if got is None:
                if not thas(param, "default") and not thas(param, "factory"):
                    self.fail(node, "PS1003", f"{what} expects keyword argument {tacc(param, 'name')}")
                got = tget(param, "default")
            args.append(got)
        return [arg for arg in args if arg is not None]

    def _fill_dict_splat(self, node: ast.Call, params: list[dict[str, Any]], what: str) -> list[dict[str, Any]]:
        """Fill a call whose keywords arrive in one runtime `dict[str, T]`.

        The compiler cannot know the key set, but it knows the callee's
        parameter table. It therefore binds the table at run time: one pass
        over the spread's keys fills matching parameter slots, catches
        duplicates and unknown names in insertion order, and packs the
        remainder for a `**kwargs` parameter.
        """

        spreads = [kw for kw in node.keywords if kw.arg is None]
        if len(spreads) != 1:
            self.fail(node, "PS2002", "one keyword spread is lowered in a call")
        spread_node = spreads[0]
        span = span_of(node, self.filename)
        varparam = next((param for param in params if tget(param, "vararg")), None)
        kwparam = next((param for param in params if tget(param, "kwarg")), None)
        positional_params = [
            param
            for param in params
            if not tget(param, "kwonly") and not tget(param, "vararg") and not tget(param, "kwarg")
        ]
        kwonly = [param for param in params if tget(param, "kwonly")]
        bindable = [param for param in positional_params if not tget(param, "posonly")] + kwonly
        if len(node.args) > len(positional_params) and varparam is None:
            self.fail(node, "PS1003", f"{what} expects {len(positional_params)} argument(s)")

        bool_t = {"kind": "bool"}
        str_t = {"kind": "str"}
        slots: dict[str, tuple[dict[str, Any], str, str]] = {}
        for param in positional_params + kwonly:
            slot = self._temp("kwv")
            flag = self._temp("kwf")
            tset(self.locals, slot, tacc(param, "type"))
            tset(self.locals, flag, bool_t)
            self.prelude.append(_assign(slot, _zero(tacc(param, "type"), span), span))
            self.prelude.append(_assign(flag, _const_bool(False, span), span))
            slots[tacc(param, "name")] = (param, slot, flag)

        extra_positional: list[dict[str, Any]] = []
        for index, arg_node in enumerate(node.args):
            if index >= len(positional_params):
                value = self._expr(arg_node, tacc(tacc(varparam, "type"), "elem") if varparam is not None else None)
                extra_positional.append(value)
                continue
            param = positional_params[index]
            value = self._expr(arg_node, tacc(param, "type"))
            if not types_equal(tacc(value, "type"), tacc(param, "type")):
                self.fail(node, "PS1003", f"argument {tacc(param, 'name')} of {what} has the wrong type")
            _param, slot, flag = slots[tacc(param, "name")]
            self.prelude.append(_assign(slot, value, span))
            self.prelude.append(_assign(flag, _const_bool(True, span), span))

        seen: set[str] = set()
        explicit_names: set[str] = set()
        capture_names: list[str] = []
        capture_pairs: list[dict[str, Any]] = []
        positional_names = {tacc(param, "name") for param in positional_params}
        kwonly_names = {tacc(param, "name") for param in kwonly}
        spread: dict[str, Any] | None = None
        for kw in node.keywords:
            if kw.arg is None:
                spread = self._expr(kw.value)
                spread_t = tacc(spread, "type")
                if _type_kind(spread_t) != "dict" or _type_kind(tacc(spread_t, "key")) != "str":
                    self.fail(kw, "PS2002", "a keyword spread takes a dict[str, T]")
                continue
            name = kw.arg
            if name in seen:
                self.fail(kw, "PS2003", f"{name} given more than once")
            if name in positional_names:
                param = next(param for param in positional_params if tacc(param, "name") == name)
                if tget(param, "posonly"):
                    self.fail(kw, "PS2003", f"{what} got {name} as a keyword for a positional-only parameter")
                index = positional_params.index(param)
                if index < len(node.args):
                    self.fail(kw, "PS2003", f"{name} given more than once")
                value = self._expr(kw.value, tacc(param, "type"))
                if not types_equal(tacc(value, "type"), tacc(param, "type")):
                    self.fail(node, "PS1003", f"argument {name} of {what} has the wrong type")
                _param, slot, flag = slots[name]
                self.prelude.append(_assign(slot, value, span))
                self.prelude.append(_assign(flag, _const_bool(True, span), span))
                seen.add(name)
                explicit_names.add(name)
                continue
            if name in kwonly_names:
                param = next(param for param in kwonly if tacc(param, "name") == name)
                value = self._expr(kw.value, tacc(param, "type"))
                if not types_equal(tacc(value, "type"), tacc(param, "type")):
                    self.fail(node, "PS1003", f"argument {name} of {what} has the wrong type")
                _param, slot, flag = slots[name]
                self.prelude.append(_assign(slot, value, span))
                self.prelude.append(_assign(flag, _const_bool(True, span), span))
                seen.add(name)
                explicit_names.add(name)
                continue
            if kwparam is None:
                self.fail(kw, "PS2003", f"unexpected keyword argument {name}")
            value = self._expr(kw.value, tacc(tacc(kwparam, "type"), "value"))
            if not types_equal(tacc(value, "type"), tacc(tacc(kwparam, "type"), "value")):
                self.fail(node, "PS1003", f"argument {name} of {what} has the wrong type")
            capture_names.append(name)
            capture_pairs.append({"key": _const_str(name, span), "value": value})
            seen.add(name)
            explicit_names.add(name)

        assert spread is not None
        spread_t = tacc(spread, "type")
        value_t = tacc(spread_t, "value")

        def spread_value_fits(want: dict[str, Any]) -> bool:
            if types_equal(value_t, want):
                return True
            return bool(tget(want, "optional") and types_equal(value_t, tacc(want, "elem")))

        for param in bindable:
            if not spread_value_fits(tacc(param, "type")):
                self.fail(
                    spread_node,
                    "PS1003",
                    f"keyword spread values for {what} are {_show(value_t)}, not {_show(tacc(param, 'type'))}",
                )
        if kwparam is not None and not spread_value_fits(tacc(tacc(kwparam, "type"), "value")):
            self.fail(
                spread_node,
                "PS1003",
                f"keyword spread values for {what} are {_show(value_t)},"
                + f" not {_show(tacc(tacc(kwparam, 'type'), 'value'))}",
            )

        spread_slot = self._temp("kwd")
        keys_slot = self._temp("kwks")
        key_slot = self._temp("kwk")
        len_slot = self._temp("kwl")
        idx_slot = self._temp("kwi")
        keys_t = {"kind": "list", "elem": str_t}
        tset(self.locals, spread_slot, spread_t)
        tset(self.locals, keys_slot, keys_t)
        tset(self.locals, key_slot, str_t)
        tset(self.locals, len_slot, {"kind": "int"})
        tset(self.locals, idx_slot, {"kind": "int"})
        spread_name = _name(spread_slot, spread_t, span)
        keys_name = _name(keys_slot, keys_t, span)
        key_name = _name(key_slot, str_t, span)
        idx_name = _name(idx_slot, {"kind": "int"}, span)
        len_name = _name(len_slot, {"kind": "int"}, span)
        self.prelude.append(_assign(spread_slot, spread, span))
        keys_call = self._abi_call("builtins", "dict.keys", [spread_name], keys_t, "ps_dict_keys", span)
        self.prelude.append(_assign(keys_slot, keys_call, span))
        self.prelude.append(_assign(len_slot, _len_call(keys_name, span), span))
        self.prelude.append(_assign(idx_slot, _const_int(0, span), span))

        def raise_type(message: dict[str, Any]) -> dict[str, Any]:
            return _ir.raise_stmt("TypeError", _mk_span(span), -1, dict_to_node(message))

        def if_node(
            cond: dict[str, Any], then: list[dict[str, Any]], otherwise: list[dict[str, Any]]
        ) -> dict[str, Any]:
            return _ir.if_stmt(
                dict_to_node(cond),
                [dict_to_node(item) for item in then],
                [dict_to_node(item) for item in otherwise],
                _mk_span(span),
            )

        def duplicate(param_name: str, capture: bool = False) -> dict[str, Any]:
            word = "keyword argument" if capture else "argument"
            return raise_type(_const_str(f"{what}() got multiple values for {word} '{param_name}'", span))

        def unexpected() -> dict[str, Any]:
            message = _concat_str(
                [
                    _const_str(f"{what}() got an unexpected keyword argument '", span),
                    key_name,
                    _const_str("'", span),
                ],
                span,
            )
            return raise_type(message)

        def value_read() -> dict[str, Any]:
            return _item(spread_name, key_name, value_t, span)

        def converted_value(want: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            raw = value_read()
            if types_equal(value_t, want):
                return [], raw
            saved = self.prelude
            self.prelude = []
            try:
                boxed = self._opt_box(raw, want, span)
            finally:
                pre = self.prelude
                self.prelude = saved
            return pre, boxed

        kwcapture = ""
        if kwparam is not None:
            kwcapture = self._temp("kwc")
            tset(self.locals, kwcapture, tacc(kwparam, "type"))

        fallback: list[dict[str, Any]]
        if kwparam is not None:
            kw_t = tacc(kwparam, "type")
            capture_pre, capture_value = converted_value(tacc(kw_t, "value"))
            fallback = [
                *capture_pre,
                _ir.setitem_stmt(
                    dict_to_node(_name(kwcapture, kw_t, span)),
                    dict_to_node(key_name),
                    dict_to_node(capture_value),
                    _mk_span(span),
                ),
            ]
        else:
            fallback = [unexpected()]
        chain = fallback
        for capture_name in reversed(capture_names):
            chain = [
                if_node(
                    _compare("==", key_name, _const_str(capture_name, span), span),
                    [duplicate(capture_name, capture=True)],
                    chain,
                )
            ]
        for param in reversed(bindable):
            _param, slot, flag = slots[tacc(param, "name")]
            convert_pre, converted = converted_value(tacc(param, "type"))
            assign_branch = [
                *convert_pre,
                _assign(slot, converted, span),
                _assign(flag, _const_bool(True, span), span),
            ]
            body = [
                if_node(
                    _compare("==", _name(flag, bool_t, span), _const_bool(True, span), span),
                    [duplicate(tacc(param, "name"), capture=tacc(param, "name") in explicit_names)],
                    assign_branch,
                )
            ]
            chain = [
                if_node(
                    _compare("==", key_name, _const_str(tacc(param, "name"), span), span),
                    body,
                    chain,
                )
            ]

        if kwparam is not None:
            pairs = [
                _ir.Pair(dict_to_node(tacc(pair, "key")), dict_to_node(tacc(pair, "value"))) for pair in capture_pairs
            ]
            packed = _ir.dict_lit(pairs, dict_to_type(tacc(kwparam, "type")), _mk_span(span))
            self.prelude.append(_assign(kwcapture, packed, span))

        loop_body = [
            _assign(key_slot, _item(keys_name, idx_name, str_t, span), span),
            *chain,
            _assign(idx_slot, _binary_int("+", idx_name, _const_int(1, span), span), span),
        ]
        self.prelude.append(
            _ir.while_stmt(
                dict_to_node(_compare("<", idx_name, len_name, span)),
                [dict_to_node(item) for item in loop_body],
                _mk_span(span),
            )
        )

        def default_value(param: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
            if not thas(param, "default") and not thas(param, "factory"):
                return [], None
            saved = self.prelude
            self.prelude = []
            try:
                if _maybe_node_kind(tget(param, "default", {})) == "tuple-default":
                    got = _replay_tuple_default(self, tacc(param, "default"), span, node)
                    self._expect(node, tacc(got, "type"), tacc(param, "type"), tacc(param, "name"))
                elif thas(param, "factory"):
                    got = self._factory_default(tacc(param, "factory"), tacc(param, "type"), node)
                elif tget(param, "optdefault"):
                    got = self._opt_box(
                        None if _node_type_kind(tacc(param, "default")) == "none" else tacc(param, "default"),
                        tacc(param, "type"),
                        tget(tacc(param, "default"), "span", span),
                    )
                else:
                    got = tacc(param, "default")
            finally:
                pre = self.prelude
                self.prelude = saved
            return pre, got

        for param in positional_params + kwonly:
            _param, slot, flag = slots[tacc(param, "name")]
            pre, default = default_value(param)
            if default is None:
                if tget(param, "kwonly"):
                    message = f"{what}() missing 1 required keyword-only argument: '{tacc(param, 'name')}'"
                else:
                    message = f"{what}() missing 1 required positional argument: '{tacc(param, 'name')}'"
                missing_branch = [raise_type(_const_str(message, span))]
            else:
                missing_branch = [*pre, _assign(slot, default, span)]
            self.prelude.append(
                if_node(
                    _compare("==", _name(flag, bool_t, span), _const_bool(False, span), span),
                    missing_branch,
                    [],
                )
            )

        args: list[dict[str, Any]] = []
        for param in positional_params:
            _param, slot, _flag = slots[tacc(param, "name")]
            args.append(_name(slot, tacc(param, "type"), span))
        if varparam is not None:
            elem = tacc(tacc(varparam, "type"), "elem")
            elems = []
            for value in extra_positional:
                if not types_equal(tacc(value, "type"), elem):
                    self.fail(node, "PS1003", f"argument {tacc(varparam, 'name')} of {what} has the wrong type")
                elems.append(value)
            args.append(
                _ir.list_lit(
                    [dict_to_node(item) for item in elems], dict_to_type(tacc(varparam, "type")), _mk_span(span)
                )
            )
        for param in kwonly:
            _param, slot, _flag = slots[tacc(param, "name")]
            args.append(_name(slot, tacc(param, "type"), span))
        if kwparam is not None:
            args.append(_name(kwcapture, tacc(kwparam, "type"), span))
        return args

    def _fill_varargs(
        self, node: ast.Call, params: list[dict[str, Any]], var_index: int, what: str
    ) -> list[dict[str, Any]]:
        fixed = params[:var_index]
        varparam = params[var_index] if tget(params[var_index], "vararg") else None
        kwparam = params[-1] if tget(params[-1], "kwarg") else None
        tail = params[var_index + 1 :]
        # Keyword-only parameters can sit before the `**kwargs` capture, so
        # split them out of the fixed prefix rather than assuming a layout.
        positional_params = [param for param in fixed if not tget(param, "kwonly")]
        kwonly = [param for param in fixed if tget(param, "kwonly")] + [
            param for param in tail if tget(param, "kwonly")
        ]
        if varparam is not None and any(kw.arg == tacc(varparam, "name") for kw in node.keywords):
            self.fail(node, "PS2002", "a starred parameter is not passed by keyword")
        positional = list(node.args[: len(positional_params)])
        extra = list(node.args[len(positional_params) :])
        slots: list[dict[str, Any] | None] = [None] * len(positional_params)
        kw_slots: list[dict[str, Any] | None] = [None] * len(kwonly)
        names = [tacc(param, "name") for param in positional_params]
        kw_names = [tacc(param, "name") for param in kwonly]
        for index, arg_node in enumerate(positional):
            tset(slots, index, self._expr(arg_node, tacc(positional_params[index], "type")))
        seen: set[str] = set()
        leftover: list[ast.keyword] = []
        for kw in node.keywords:
            assert kw.arg is not None
            if kw.arg in names:
                index = names.index(kw.arg)
                if tget(positional_params[index], "posonly"):
                    self.fail(kw, "PS2003", f"{what} got {kw.arg} as a keyword for a positional-only parameter")
                if index < len(positional) or kw.arg in seen:
                    self.fail(kw, "PS2003", f"{kw.arg} given more than once")
                seen.add(kw.arg)
                tset(slots, index, self._expr(kw.value, tacc(positional_params[index], "type")))
            elif kw.arg in kw_names:
                index = kw_names.index(kw.arg)
                if kw.arg in seen:
                    self.fail(kw, "PS2003", f"{kw.arg} given more than once")
                seen.add(kw.arg)
                tset(kw_slots, index, self._expr(kw.value, tacc(kwonly[index], "type")))
            elif kwparam is not None:
                leftover.append(kw)
            else:
                self.fail(kw, "PS2003", f"unexpected keyword argument {kw.arg}")
        args: list[dict[str, Any]] = []
        for index, param in enumerate(positional_params):
            got = slots[index]
            if got is None:
                if not thas(param, "default"):
                    self.fail(node, "PS1003", f"{what} expects {len(positional_params)} argument(s)")
                got = tacc(param, "default")
            if not types_equal(tacc(got, "type"), tacc(param, "type")):
                self.fail(node, "PS1003", f"argument {tacc(param, 'name')} of {what} has the wrong type")
            args.append(got)
        span = span_of(node, self.filename)
        if varparam is not None:
            elem = tacc(tacc(varparam, "type"), "elem")
            elems = []
            for arg_node in extra:
                value = self._expr(arg_node, elem)
                if not types_equal(tacc(value, "type"), elem):
                    self.fail(node, "PS1003", f"argument {tacc(varparam, 'name')} of {what} has the wrong type")
                elems.append(value)
            args.append(
                _ir.list_lit([dict_to_node(e) for e in elems], _mk_type(tacc(varparam, "type")), _mk_span(span))
            )
        elif extra:
            self.fail(node, "PS1003", f"{what} expects {len(positional_params)} argument(s)")
        for index, param in enumerate(kwonly):
            got = kw_slots[index]
            if got is None:
                if not thas(param, "default"):
                    self.fail(node, "PS1003", f"{what} expects keyword argument {tacc(param, 'name')}")
                got = tacc(param, "default")
            if not types_equal(tacc(got, "type"), tacc(param, "type")):
                self.fail(node, "PS1003", f"argument {tacc(param, 'name')} of {what} has the wrong type")
            args.append(got)
        if kwparam is not None:
            pairs = []
            for kw in leftover:
                value = self._expr(kw.value, tacc(tacc(kwparam, "type"), "value"))
                if not types_equal(tacc(value, "type"), tacc(tacc(kwparam, "type"), "value")):
                    self.fail(node, "PS1003", f"argument {kw.arg} of {what} has the wrong type")
                key = _const_str(str(kw.arg), span)
                pairs.append({"key": key, "value": value})
            args.append(
                _ir.dict_lit(
                    [_ir.Pair(dict_to_node(tacc(p, "key")), dict_to_node(tacc(p, "value"))) for p in pairs],
                    _mk_type(tacc(kwparam, "type")),
                    _mk_span(span),
                )
            )
        return args

    def _set_call(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        self._reject_keywords(node)
        if len(node.args) > 1:
            self.fail(node, "PS2003", "set expects 1 argument(s)")
        if not node.args:
            if expect is None or not tget(expect, "set"):
                self.fail(node, "PS1001", "an empty set needs a set annotation")
            return _ir.list_lit([], _mk_type(expect), _mk_span(span))
        source = self._expr(node.args[0])
        if _node_type_kind(source) == "class" and not tget(tacc(source, "type"), "island"):
            # set(it) over a user iterable class: the shared resolver
            # materializes the elements (issue #446).
            pair = self._class_iterable_value(node, source, span)
            if pair is not None:
                source = pair[0]
        if _node_type_kind(source) != "list":
            self.fail(node, "PS2002", "set() takes a list of int or str")
        elem = tacc(tacc(source, "type"), "elem")
        if _type_kind(elem) not in {"int", "str"} or tget(tacc(source, "type"), "set"):
            self.fail(node, "PS2002", "set elements are int or str")
        typ = _t_list(elem, True)
        if expect and tget(expect, "set"):
            self._expect(node, typ, expect, "set")
        folded = _const_set(source, typ, span)
        if folded is not None:
            return folded
        dest = self._temp("set")
        tset(self.locals, dest, typ)
        self.prelude.append(_assign(dest, _ir.list_lit([], _mk_type(typ), _mk_span(span)), span))
        self.prelude.extend(self._set_absorb(dest, typ, source, span))
        return _name(dest, typ, span)

    def _frozenset_call(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        """A list or set display of const str or const int, or one str constant, is the set list.

        A str constant is the set of its characters, in order, first duplicate kept.
        Bytes, a name, a comprehension, and anything else stay fenced. The value
        is marked frozen so .add and .remove on it do not lower. There is no frozenset kind.
        """
        if node.keywords or len(node.args) != 1:
            self.fail(node, "PS2002", "call to frozenset is not lowered")
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return self._frozenset_str(node, arg, span, expect)
        if not isinstance(arg, (ast.List, ast.Set)):
            self.fail(node, "PS2002", "call to frozenset is not lowered")
        folded = self._frozen_const_elems(arg)
        if folded is None:
            self.fail(node, "PS2002", "call to frozenset is not lowered")
        kind, elems = folded
        typ = _t_list(_t_leaf(kind), True)
        if expect is not None and tget(expect, "set"):
            self._expect(node, typ, expect, "frozenset")
        return _ir.list_lit([dict_to_node(e) for e in elems], _mk_type(typ), _mk_span(span), True)

    def _frozen_const_elems(self, node: ast.List | ast.Set) -> tuple[str, list[dict[str, Any]]] | None:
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
        return kinds[0], elems

    def _frozenset_str(
        self, node: ast.Call, arg: ast.Constant, span: dict[str, Any], expect: dict[str, Any] | None
    ) -> dict[str, Any]:
        text = tacc(self._const(arg, span_of(arg, self.filename)), "value")
        assert isinstance(text, str)
        char_span = span_of(arg, self.filename)
        elems: list[dict[str, Any]] = []
        seen: list[str] = []
        for ch in text:
            if ch in seen:
                continue
            seen.append(ch)
            elems.append(_const_str(ch, char_span))
        typ = _t_list(_t_leaf("str"), True)
        if expect is not None and tget(expect, "set"):
            self._expect(node, typ, expect, "frozenset")
        return _ir.list_lit([dict_to_node(e) for e in elems], _mk_type(typ), _mk_span(span), True)

    def _note_frozen(self, name: str, node: ast.expr) -> None:
        if self._binding_is_frozen(node):
            self.frozen_names.add(name)
        else:
            self.frozen_names.discard(name)

    def _note_httpsrv_handler(self, name: str, value: dict[str, Any]) -> None:
        """The handler class of a bound http.server value (issue #1270).

        The server value is a runtime record, so the handler class cannot
        live in it: the construction call carries the class name on the
        call node, and the binding copies it under the local the server
        was assigned to. `serve_forever` reads the name back to build the
        dispatch the accept loop runs.
        """
        handler = str(tget(value, "name", ""))
        if not handler:
            self.httpsrv_handlers.pop(name, None)
            return
        if tget(tget(value, "type", {}), "kind") == "class" and tget(tacc(value, "type"), "name") == "HTTPServer":
            tset(self.httpsrv_handlers, name, handler)

    def _note_server_callback(self, name: str, value: dict[str, Any]) -> None:
        """The callback frame class of a bound asyncio server value (issue #1281).

        The server value is a runtime record, so the callback's frame class
        cannot live in it: the construction call carries the frame class
        name on the call node, and the binding copies it under the local
        the server was assigned to. `serve_forever` reads the name back to
        type the frame the callback call answers.
        """
        frame = str(tget(value, "server_frame", ""))
        if not frame:
            self.server_callbacks.pop(name, None)
            return
        if tget(tget(value, "type", {}), "kind") == "class" and tget(tacc(value, "type"), "name") == "Server":
            tset(self.server_callbacks, name, frame)

    def _binding_is_frozen(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "frozenset":
            return True
        if isinstance(node, ast.Name):
            if node.id in self.frozen_names:
                return True
            found = self.constants.get(node.id)
            if isinstance(found, dict) and bool(tget(found, "frozen")):
                return True
            # A module-scope call result binds a slot (#502) instead of a
            # constant, so the frozen marker of a folded frozenset lives on
            # the slot. `.add`/`.remove` on the name must stay fenced.
            slot = self.global_slots.get(node.id)
            return isinstance(slot, dict) and bool(tget(slot, "frozen"))
        if isinstance(node, ast.IfExp):
            return self._binding_is_frozen(node.body) or self._binding_is_frozen(node.orelse)
        if isinstance(node, ast.BoolOp):
            return any(self._binding_is_frozen(value) for value in node.values)
        return False

    def _bool_call(self, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
        self._reject_keywords(node)
        if len(node.args) != 1:
            self.fail(node, "PS2003", "bool expects 1 argument(s)")
        # The argument is consumed for its truthiness, so the join inside a
        # mixed `bool(x or 0)` is the degradation the consumer asked for
        # (#1706).
        arg = self._expr(node.args[0], {"kind": "bool"})
        folded = _static_builtin_fold("bool", arg, span, fence=self)
        if folded is not None:
            return folded
        kind = _node_type_kind(arg)
        if kind == "class" and not tget(tacc(arg, "type"), "optional") and not tget(tacc(arg, "type"), "island"):
            dispatched = self._truthy_dispatch(node, arg, span)
            if dispatched is not None:
                return dispatched
            return _const_bool(True, span)
        if kind not in {"bool", "int", "float", "str", "bytes", "list", "dict", "union"}:
            self.fail(node, "PS2002", f"bool() of {kind} is not lowered")
        return self._truthy(arg, span)

    def _list_call(self, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None) -> dict[str, Any]:
        self._reject_keywords(node)
        if not node.args:
            # list(): the empty display spelled as a call, typed through
            # the expect channel exactly like the set() nullary form.
            if expect is None or _type_kind(expect) != "list" or tget(expect, "set"):
                self.fail(node, "PS1001", "an empty list() needs the type its writes or annotation prove")
            return _list_node([], expect, span)
        if len(node.args) != 1:
            self.fail(node, "PS2003", "list expects 1 argument(s)")
        source = self._expr(node.args[0])
        src_t = tacc(source, "type")
        if _type_kind(src_t) == "iter":
            # list(it): drain the remaining elements and move the cursor to
            # the end, like CPython's consuming list(iterator).
            elem = tacc(src_t, "elem")
            if _type_kind(elem) == "bool":
                self.fail(node, "PS2002", "list[bool] is not lowered")
            typ = _t_list(elem)
            if expect is not None and _type_kind(expect) == "list":
                self._expect(node, typ, expect, "list")
            itn = self._pin(source, self.prelude, span)
            int_t = _t_leaf("int")
            seq_t = _t_list(elem)
            seq_r = self._abi_call("builtins", "iter.seq", [itn], seq_t, "ps_iter_seq", span)
            idx_r = self._abi_call("builtins", "iter.idx", [itn], int_t, "ps_iter_idx", span)
            out = self._temp("dr")
            tset(self.locals, out, typ)
            self.prelude.extend(
                [
                    _assign(
                        out,
                        self._abi_call(
                            "builtins",
                            "list",
                            [
                                seq_r,
                                idx_r,
                                _const_int(0, span),
                                _const_int(1, span),
                                _const_int(0, span),
                                _const_int(1, span),
                            ],
                            typ,
                            "ps_seq_slice",
                            span,
                        ),
                        span,
                    ),
                    _ir.expr_stmt(
                        dict_to_node(
                            self._abi_call(
                                "builtins",
                                "iter.set_idx",
                                [itn, _len_call(seq_r, span)],
                                _t_leaf("none"),
                                "ps_iter_set_idx",
                                span,
                            )
                        ),
                        _mk_span(span),
                    ),
                ]
            )
            return _name(out, typ, span)
        if _type_kind(src_t) == "class" and not tget(src_t, "island"):
            # list(it) on a user iterable class: the shared resolver drains
            # the remaining elements (the eager model, issue #446).
            pair = self._class_iterable_value(node, source, span)
            if pair is not None:
                got, elem = pair
                if _type_kind(elem) == "bool":
                    self.fail(node, "PS2002", "list[bool] is not lowered")
                typ = _t_list(elem)
                if expect is not None and _type_kind(expect) == "list":
                    self._expect(node, typ, expect, "list")
                return got
        if _type_kind(src_t) == "dict":
            # Iterating a dict yields its keys: list(d) is list(d.keys()).
            key_t = tacc(src_t, "key")
            if tacc(key_t, "kind") not in {"int", "str"}:
                self.fail(node, "PS2002", "dict keys are int or str")
            keys_t = {"kind": "list", "elem": key_t}
            keys = self._abi_call("builtins", "dict.keys", [source], keys_t, "ps_dict_keys", span)
            source = self._pin(keys, self.prelude, span)
            src_t = keys_t
        if _type_kind(src_t) == "class" and tget(self.classes.get(str(tget(src_t, "name")), {}), "tuple"):
            # list(row) copies the fields out in order. Every field must
            # share one type: a heterogeneous tuple has no element type for
            # the list. The reads are pure, so one pinned tuple value can
            # feed every field access.
            fields = tacc(self.classes[tacc(src_t, "name")], "fields")
            if not fields:
                self.fail(node, "PS2002", "list() of an empty tuple has no element type")
            first = tacc(fields[0], "type")
            for field in fields[1:]:
                if not types_equal(tacc(field, "type"), first):
                    self.fail(node, "PS2002", "list() of a heterogeneous tuple has no element type")
            if _type_kind(first) == "bool":
                self.fail(node, "PS2002", "list[bool] is not lowered")
            typ = _t_list(first)
            if expect is not None and _type_kind(expect) == "list":
                self._expect(node, typ, expect, "list")
            pinned = self._pin(source, self.prelude, span)
            elems = [_attr(pinned, tacc(field, "name"), tacc(field, "type"), span) for field in fields]
            return _ir.list_lit([dict_to_node(elem) for elem in elems], _mk_type(typ), _mk_span(span))
        if _type_kind(src_t) == "str":
            # list of a str is the list of its one-character strs. The
            # comprehension spelling is semantically exact but pays the
            # iteration temporaries and append growth per cell; the runtime
            # expansion materializes the same fresh backing copies in one
            # pre-sized sequence (issue #2158).
            elem = _t_leaf("str")
            typ = _t_list(elem)
            if expect is not None and _type_kind(expect) == "list":
                self._expect(node, typ, expect, "list")
            return self._abi_call("builtins", "list", [source], typ, "ps_str_chars", span)
        if _type_kind(src_t) == "bytes":
            # list of bytes is the list of its byte ints - exactly what
            # iterating it yields, so the lowering is the comprehension the
            # user could have written. The source pins once so its side
            # effects run once; the comprehension target sits in the
            # comprehension's own scope, so nothing outside observes it.
            pinned = self._pin(source, self.prelude, span)
            comp = ast.copy_location(
                ast.ListComp(
                    elt=ast.Name(id="_listc", ctx=ast.Load()),
                    generators=[
                        ast.comprehension(
                            target=ast.Name(id="_listc", ctx=ast.Store()),
                            iter=ast.Name(id=tacc(pinned, "id"), ctx=ast.Load()),
                            ifs=[],
                            is_async=0,
                        )
                    ],
                ),
                node,
            )
            ast.fix_missing_locations(comp)
            return self._expr(comp, expect)
        if _type_kind(src_t) != "list":
            self.fail(node, "PS2002", "list() takes a list, a tuple, a set, or *args")
        elem = tacc(src_t, "elem")
        if _type_kind(elem) == "bool":
            self.fail(node, "PS2002", "list[bool] is not lowered")
        typ = _t_list(elem)
        if expect is not None and _type_kind(expect) == "list":
            self._expect(node, typ, expect, "list")
        if _node_kind(source) == "list" and not tget(tacc(source, "type"), "set"):
            return _ir.list_lit([dict_to_node(e) for e in tacc(source, "elems")], _mk_type(typ), _mk_span(span))
        return self._abi_call(
            "builtins",
            "list",
            [
                source,
                _const_int(0, span),
                _const_int(0, span),
                _const_int(0, span),
                _const_int(0, span),
                _const_int(1, span),
            ],
            typ,
            "ps_seq_slice",
            span,
        )

    def _set_algebra(
        self, span: dict[str, Any], left: dict[str, Any], right: dict[str, Any], which: str
    ) -> dict[str, Any]:
        """A new set from two set/list operands: `a | b`, `a & b`, `a - b`, `a ^ b`.

        The result is a fresh set; the operands are read through `_set_absorb`-style
        loops, each insert gated by a membership test against the other operand
        for inter/diff/xor (`which` is `union`, `inter`, `diff`, or `xor`)."""
        elem = tacc(tacc(left, "type"), "elem")
        typ = _t_list(elem, True)
        dest = self._temp("set")
        tset(self.locals, dest, typ)
        self.prelude.append(_assign(dest, _ir.list_lit([], _mk_type(typ), _mk_span(span)), span))
        if which == "union":
            self.prelude.extend(self._set_absorb(dest, typ, left, span))
            self.prelude.extend(self._set_absorb(dest, typ, right, span))
            return _name(dest, typ, span)
        # inter: keep members of `right`; diff: drop them; xor: both diffs.
        pairs = [(left, right)] if which != "xor" else [(left, right), (right, left)]
        int_t = _t_leaf("int")
        for source, other in pairs:
            src = self._temp("src")
            oth = self._temp("oth")
            idx = self._temp("idx")
            length = self._temp("len")
            item = self._temp("item")
            tset(self.locals, src, tacc(source, "type"))
            tset(self.locals, oth, tacc(other, "type"))
            tset(self.locals, idx, int_t)
            tset(self.locals, length, int_t)
            tset(self.locals, item, elem)
            item_n = _name(item, elem, span)
            body = [
                _assign(
                    item,
                    _subscript_node(_name(src, tacc(source, "type"), span), _name(idx, int_t, span), elem, span),
                    span,
                ),
                _ir.if_stmt(
                    dict_to_node(_contains_node(_name(oth, tacc(other, "type"), span), item_n, which != "inter", span)),
                    [dict_to_node(stmt) for stmt in self._set_insert_stmts(_name(dest, typ, span), typ, item_n, span)],
                    [],
                    _mk_span(span),
                ),
                _assign(idx, _binary_int("+", _name(idx, int_t, span), _const_int(1, span), span), span),
            ]
            self.prelude.extend(
                [
                    _assign(src, source, span),
                    _assign(oth, other, span),
                    _assign(length, _len_of(_name(src, tacc(source, "type"), span), int_t, span), span),
                    _assign(idx, _const_int(0, span), span),
                    _ir.while_stmt(
                        dict_to_node(_compare("<", _name(idx, int_t, span), _name(length, int_t, span), span)),
                        [dict_to_node(stmt) for stmt in body],
                        _mk_span(span),
                    ),
                ]
            )
        return _name(dest, typ, span)

    def _set_absorb(
        self, dest: str, typ: dict[str, Any], source: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        elem = tacc(typ, "elem")
        int_t = _t_leaf("int")
        src = self._temp("src")
        idx = self._temp("idx")
        length = self._temp("len")
        item = self._temp("item")
        tset(self.locals, src, tacc(source, "type"))
        tset(self.locals, idx, int_t)
        tset(self.locals, length, int_t)
        tset(self.locals, item, elem)
        body = [
            _assign(
                item, _subscript_node(_name(src, tacc(source, "type"), span), _name(idx, int_t, span), elem, span), span
            ),
            *self._set_insert_stmts(_name(dest, typ, span), typ, _name(item, elem, span), span),
            _assign(idx, _binary_int("+", _name(idx, int_t, span), _const_int(1, span), span), span),
        ]
        return [
            _assign(src, source, span),
            _assign(length, _len_of(_name(src, tacc(source, "type"), span), int_t, span), span),
            _assign(idx, _const_int(0, span), span),
            _ir.while_stmt(
                dict_to_node(_compare("<", _name(idx, int_t, span), _name(length, int_t, span), span)),
                [dict_to_node(stmt) for stmt in body],
                _mk_span(span),
            ),
        ]

    def _set_insert_stmts(
        self, hay: dict[str, Any], typ: dict[str, Any], value: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        elem = tacc(typ, "elem")
        slot = self._temp("elt")
        tset(self.locals, slot, elem)
        needle = _name(slot, elem, span)
        missing = _contains_node(hay, needle, True, span)
        push = _ir.expr_stmt(
            dict_to_node(
                _ir.call(
                    _ir.module_callee("builtins", "list.append"),
                    [dict_to_node(hay), dict_to_node(needle)],
                    _mk_type(_t_leaf("none")),
                    _mk_span(span),
                    "ps_list_push",
                    "",
                    -1,
                )
            ),
            _mk_span(span),
        )
        return [
            _assign(slot, value, span),
            _ir.if_stmt(dict_to_node(missing), [dict_to_node(push)], [], _mk_span(span)),
        ]

    def _one_str_pattern(self, node: ast.expr, value: dict[str, Any]) -> bool:
        """True when this is re.compile of one str constant plus constant flags.

        That is the call a function already lowers to a Pattern, keywords
        included — the fill lane fills them before the value reaches here. The
        stored value is that call, copied at each use. Anything else is not
        this form.
        """
        if not isinstance(node, ast.Call) or len(node.args) not in {1, 2}:
            return False
        arg = node.args[0]
        if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
            return False
        if len(node.args) == 2:
            lowered_args = tget(value, "args") or []
            flag = lowered_args[1] if len(lowered_args) == 2 else None
            if _maybe_node_kind(flag) != "const" or _maybe_node_type_kind(flag) != "int":
                return False
        if _maybe_node_kind(value) != "call":
            return False
        callee = tget(value, "callee")
        if _maybe_node_kind(callee) != "module" or tget(callee, "module") != "re" or tget(callee, "name") != "compile":
            return False
        typ = tget(value, "type")
        return _maybe_type_kind(typ) == "class" and tget(typ, "name") == "Pattern"

    def _all_any(self, node: ast.Call, span: dict[str, Any], want_all: bool) -> dict[str, Any]:
        label = "all" if want_all else "any"
        self._reject_keywords(node)
        if len(node.args) != 1:
            self.fail(node, "PS2003", f"{label} expects 1 argument(s)")
        arg = node.args[0]
        if isinstance(arg, (ast.GeneratorExp, ast.ListComp)):
            return self._all_any_comp(arg, span, want_all)
        source = self._expr(arg)
        if _node_type_kind(source) == "class" and not tget(tacc(source, "type"), "island"):
            # any/all over a user iterable class: the shared resolver
            # materializes the elements (issue #446), then the list scan
            # answers.
            pair = self._class_iterable_value(node, source, span)
            if pair is not None:
                source, elem_pair = pair
                elem = elem_pair
                if _type_kind(elem) not in {"bool", "int", "float", "str", "bytes", "list", "dict", "class"}:
                    self.fail(node, "PS2002", f"{label}() of {_show(elem)} is not lowered")
                return self._all_any_scan(source, elem, span, want_all, label)
        if _node_type_kind(source) != "list":
            self.fail(node, "PS2002", f"{label}() takes a list")
        elem = tacc(tacc(source, "type"), "elem")
        if _type_kind(elem) not in {"bool", "int", "float", "str", "bytes", "list", "dict"}:
            self.fail(node, "PS2002", f"{label}() of {_show(elem)} is not lowered")
        return self._all_any_scan(source, elem, span, want_all, label)

    def _all_any_scan(
        self,
        source: dict[str, Any],
        elem: dict[str, Any],
        span: dict[str, Any],
        want_all: bool,
        label: str,
    ) -> dict[str, Any]:
        """The list scan behind `all` and `any`."""
        int_t = _t_leaf("int")
        bool_t = _t_leaf("bool")
        seq = self._temp("seq")
        idx = self._temp("idx")
        length = self._temp("len")
        result = self._temp("pred")
        tset(self.locals, seq, tacc(source, "type"))
        tset(self.locals, idx, int_t)
        tset(self.locals, length, int_t)
        tset(self.locals, result, bool_t)
        item = _subscript_node(_name(seq, tacc(source, "type"), span), _name(idx, int_t, span), elem, span)
        truth = self._truthy(item, span)
        stop = _assign(idx, _name(length, int_t, span), span)
        step = _assign(idx, _binary_int("+", _name(idx, int_t, span), _const_int(1, span), span), span)
        if want_all:
            cond = _ir.unary("not", dict_to_node(truth), _mk_type(bool_t), _mk_span(span))
            hit = _const_bool(False, span)
        else:
            cond = truth
            hit = _const_bool(True, span)
        self.prelude.extend(
            [
                _assign(seq, source, span),
                _assign(idx, _const_int(0, span), span),
                _assign(length, _len_of(_name(seq, tacc(source, "type"), span), int_t, span), span),
                _assign(result, _const_bool(want_all, span), span),
                _ir.while_stmt(
                    dict_to_node(_compare("<", _name(idx, int_t, span), _name(length, int_t, span), span)),
                    [
                        dict_to_node(
                            _ir.if_stmt(
                                dict_to_node(cond),
                                [dict_to_node(_assign(result, hit, span)), dict_to_node(stop)],
                                [dict_to_node(step)],
                                _mk_span(span),
                            )
                        )
                    ],
                    _mk_span(span),
                ),
            ]
        )
        return _name(result, bool_t, span)

    def _all_any_comp(
        self, comp: ast.GeneratorExp | ast.ListComp, span: dict[str, Any], want_all: bool
    ) -> dict[str, Any]:
        """`all`/`any` over a comprehension: the eager comp loop updates a
        bool accumulator instead of materializing the element list, so a
        bool element never builds a `list[bool]` (still fenced elsewhere)."""
        result = self._temp("pred")
        tset(self.locals, result, {"kind": "bool"})
        self._comp(comp, span, None, pred=(result, want_all))
        return _name(result, {"kind": "bool"}, span)


def _subscript_node(
    value: dict[str, Any], index: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The subscript read node."""
    return _ir.subscript(dict_to_node(value), dict_to_node(index), _mk_type(typ), _mk_span(span))


def _contains_node(hay: dict[str, Any], needle: dict[str, Any], negated: bool, span: dict[str, Any]) -> dict[str, Any]:
    """The membership node."""
    return _ir.contains(dict_to_node(hay), dict_to_node(needle), _mk_type(_t_leaf("bool")), _mk_span(span), negated)


def _len_of(seq: dict[str, Any], int_t: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The builtin len call node with the given int type."""
    return _ir.call(_ir.builtin("len"), [dict_to_node(seq)], _mk_type(int_t), _mk_span(span), "", "", -1)


def _const_set(source: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
    """A constant list becomes the set list the IR already stores, first occurrence kept."""

    if _maybe_node_kind(source) != "list":
        return None
    elems: list[dict[str, Any]] = []
    seen: list[Any] = []
    for item in tacc(source, "elems"):
        if _maybe_node_kind(item) != "const":
            return None
        if tacc(item, "value") in seen:
            continue
        seen.append(tacc(item, "value"))
        elems.append(item)
    return _ir.list_lit([dict_to_node(e) for e in elems], _mk_type(typ), _mk_span(span))


def _float_special_arg(node: ast.Call) -> str | None:
    """float() of an inf or nan spelling is the float const math.inf / math.nan already use.

    Optional leading sign and surrounding ASCII whitespace. A name, a number
    string, bytes, and any other argument stay on the ordinary path.
    """
    if node.keywords or len(node.args) != 1:
        return None
    arg = node.args[0]
    if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
        return None
    body = arg.value.strip(_ASCII_SPACE)
    sign = ""
    if body[:1] in "+-":
        sign = body[0]
        body = body[1:]
    kind = _FLOAT_WORDS.get(body.lower())
    if kind is None:
        return None
    if kind == "nan":
        return "nan"
    if sign == "-":
        return "-inf"
    return "inf"
