"""Typing-annotation lowering, split verbatim from `lower._classes`.

`AnnotationMixin` holds the annotation family plus the tuple, iterator and
optional shapes it owns; `ClassesMixin` composes it, so every method stays
reachable as `self._annotation(...)` and friends. The module-level helpers
(`_param`, `_type_slug` and friends) moved with the family so nothing here
back-imports `lower._classes`. Every body below is the code that lived in
`lower._classes`, unchanged: the IR and diagnostics are byte-identical.
"""

from __future__ import annotations

import ast
from typing import Any, NoReturn

from pyscriptc import _irnode as _ir
from pyscriptc.boxed import island_class_type
from pyscriptc.builtins import EXCEPTIONS
from pyscriptc.coro import _RESUME_FUNC, RESULT, SEND, STATE, TASK, THROW, YREADY
from pyscriptc.ctfe import MISSING, evaluate_ast
from pyscriptc.ffitypes import handle_type
from pyscriptc.ir import type_key
from pyscriptc.lower._core import (
    _BARE_CONTAINER_NAMES,
    _DICT_FORMS,
    _LIST_FORMS,
    _SET_FORMS,
    _UNRESOLVED_KIND,
    Fence,
    _has_typevar,
    _show,
    _subst_type,
)
from pyscriptc.reflection import kwargs_parameter_note
from pyscriptc.restlower import alias_name
from pyscriptc.tacc import tacc, tget, tset
from pyscriptc.tirserde import dict_to_node, dict_to_span, dict_to_type


def _type(typ: dict[str, Any]) -> dict[str, Any]:
    """The exact type dict one dict-IR type spells, via the typed record.

    Every type this module returns rounds through a `_irnode.T` record and
    back: `node_to_dict` reproduces the dict key for key, and `dict_to_type`
    refuses a shape the typed record cannot carry, so a drifted type dict
    fails here instead of at the emitter. A tuple-over-TypeVar template
    (issue #412) never reaches the typed record: its `tuple_template`
    field list has no typed spelling, so the raw dict passes through and
    The `Iterator[T]` template (issue #1432) is the same shape: the
    template marker has no typed spelling, so the raw dict passes through
    and the substitution re-forms the concrete cursor class.
    """
    if _carries_tuple_template(typ):
        return typ
    return dict_to_type(typ)


def _carries_tuple_template(typ: dict[str, Any]) -> bool:
    """True when a type (or a type nested in it) carries a tuple-over-TypeVar
    template (issue #412) or an `Iterator[T]` template (issue #1432). The
    typed record cannot spell the template, so such a type stays a plain
    dict until the substitution re-forms the concrete class."""
    if not isinstance(typ, dict):
        return False
    if tget(typ, "union"):
        # A tagged-sum union type (issue #1677): the `arms` list has no typed
        # spelling, so the union stays a plain dict. The emitter only reads
        # the kind and name, which survive either way.
        return True
    if tget(typ, "tuple_template") is not None or tget(typ, "tuple_var"):
        return True
    if tget(typ, "iterator_template") is not None:
        return True
    for key in ("elem", "key", "value", "return"):
        inner = tget(typ, key)
        if isinstance(inner, dict) and _carries_tuple_template(inner):
            return True
    for key in ("params", "tuple_template"):
        for inner in tget(typ, key) or []:
            if isinstance(inner, dict) and _carries_tuple_template(inner):
                return True
    return False


_META_OPAQUE = object()
_UNWRAP_FORMS = frozenset({"Final", "ClassVar", "Annotated", "Required", "NotRequired"})
_NEVER_ALIASES = frozenset({"NoReturn", "Never"})
_DYNAMIC_ANNOTATIONS = frozenset({"object", "Any", "Protocol", "TypeVar", "Generic", "Callable", "ABC"})
_IO_HANDLES = {"BinaryIO": "BytesIO", "TextIO": "TextIO"}


class AnnotationMixin:
    def _signature(
        self, fn: ast.FunctionDef, class_name: str | None, kind: str = "method"
    ) -> tuple[list[dict[str, Any]], dict[str, Any]] | None:
        """The lowered signature of one `def`, or None for an unprovable one.

        The optional-failure mode serves the return-type inference peek
        (#500): a default peeked inside `_signature` sees parameters with
        no default at all (the default is only a value at the call site,
        never during the body), and any other fence means the signature
        never proves, so the peek returns None and the caller keeps its
        fence.
        """
        if fn.args.defaults and self.inf_peek:
            # The peek at this def's own return type: strip the defaults so
            # a typed default never doubles as the body's parameter type.
            saved_defaults = fn.args.defaults
            fn.args.defaults = []
            try:
                return self._signature(fn, class_name, kind)
            finally:
                fn.args.defaults = saved_defaults
        # `**kwargs` capture stays lowered (packed into dict[str, T] by
        # `_fill_varargs`); `/`-positional and `*`-keyword parameters normalize
        # into the named-parameter machinery instead: positional-only
        # parameters refuse keywords, keyword-only ones must be passed by
        # name. See `_fill_args`/`_fill_varargs` for the binding rules.
        pos_marks = [True] * len(fn.args.posonlyargs) + [False] * len(fn.args.args)
        args = list(fn.args.posonlyargs) + list(fn.args.args)
        params: list[dict[str, Any]] = []
        if kind in {"property", "cached_property"}:
            if fn.args.vararg is not None or fn.args.kwarg is not None or len(args) != 1 or args[0].arg != "self":
                code = "a property's only parameter is self"
                if kind == "cached_property":
                    code = "a cached property's only parameter is self"
                self.fail(fn, "PS2002", code)
            if args[0].annotation is not None:
                self.fail(args[0], "PS2002", "self is not annotated")
            if class_name is None:
                self.fail(fn, "PS1201", "decorators are not lowered")
            params.append({"name": "self", "type": _type({"kind": "class", "name": class_name})})
            args = []
            pos_marks = []
        elif kind == "class":
            if not args or args[0].arg != "cls":
                self.fail(fn, "PS2002", "a classmethod's first parameter must be cls")
            if args[0].annotation is not None:
                self.fail(args[0], "PS2002", "cls is not annotated")
            # cls is not a value. Class.method(...) does not pass the class object.
            args = args[1:]
            pos_marks = pos_marks[1:]
        elif kind == "static":
            pass
        elif class_name is not None:
            if not args or args[0].arg != "self":
                self.fail(fn, "PS2002", "a method's first parameter must be self")
            if args[0].annotation is not None:
                self.fail(args[0], "PS2002", "self is not annotated")
            params.append({"name": "self", "type": _type({"kind": "class", "name": class_name})})
            args = args[1:]
            pos_marks = pos_marks[1:]
        defaults = list(fn.args.defaults)
        missing = len(args) - len(defaults)
        exit_carriers = self._exit_carrier_types(fn, args)
        for index, arg in enumerate(args):
            default = defaults[index - missing] if index >= missing else None
            if exit_carriers is not None and index < len(exit_carriers) and exit_carriers[index] is not None:
                param = {"name": arg.arg, "type": exit_carriers[index]}
            else:
                param = _param(self, arg, fn, default)
            if pos_marks[index]:
                tset(param, "posonly", True)
            if index >= missing:
                self._param_default(arg, defaults[index - missing], param)
            params.append(param)
        if fn.args.vararg is not None:
            vararg = fn.args.vararg
            if vararg.annotation is None:
                self.fail(vararg, "PS1001", f"parameter {vararg.arg} needs an annotation")
            elem = self._annotation(vararg.annotation)
            if tacc(elem, "kind") == "bool":
                self.fail(vararg, "PS2002", "list[bool] is not lowered")
            params.append({"name": vararg.arg, "type": _type({"kind": "list", "elem": elem}), "vararg": True})
        for karg, kdef in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True):
            param = _param(self, karg, fn, kdef)
            tset(param, "kwonly", True)
            if kdef is not None:
                self._param_default(karg, kdef, param)
            params.append(param)
        if fn.args.kwarg is not None:
            kwarg = fn.args.kwarg
            if kwarg.annotation is None:
                self.fail(fn, "PS1202", f"{fn.name} declares **{kwarg.arg}: {kwargs_parameter_note()}")
            value = self._annotation(kwarg.annotation)
            if tacc(value, "kind") == "bool":
                self.fail(kwarg, "PS2002", "dict values of bool are not lowered")
            params.append(
                {
                    "name": kwarg.arg,
                    "type": _type({"kind": "dict", "key": {"kind": "str"}, "value": value}),
                    "kwarg": True,
                }
            )
        if fn.returns is None:
            # Inference from the body (issue #500): the return peek runs the
            # signature pass on this def and keeps the return type when the
            # body alone proves one. Defaults are stripped for the peek, so
            # a typed default never doubles as the body's parameter type
            # (the body sees call-site arguments, not defaults). No proof,
            # no fence from the peek: the caller keeps its own diagnostic.
            bridged = self._infer_signature(fn)
            if bridged is None:
                # The checker's proof is the fallback for the body's own
                # proof (it types the whole body, so it sees returns the
                # subset's peek cannot lower).
                bridged = self._bridged_signature(fn)
            if bridged is None:
                self.fail(fn, "PS1001", f"{fn.name} needs a return annotation")
            ret = bridged
        else:
            ret = self._annotation(fn.returns)
            # A nominal subclass return keeps the annotated base type.
            # Closed-world virtual dispatch reads the runtime layout at the
            # use site, so widening the signature no longer loses the
            # override and a factory may answer different subclasses over
            # the same annotation.
            # The generator-frame return (G3b, issue #442): a def whose
            # every `return` hands back one generator frame under an
            # iterator-shaped annotation keeps the frame as the signature's
            # return type, exactly the way the covariant subclass keeps its
            # concrete class. Dispatch is static: an `iter_`-cursor return
            # type would make the call site's `for`/`next()` read the
            # frame's fields as a list cell (the #441 segfault shape), and
            # the annotation stays the accepted contract through the
            # `_accepts_protocol` iterator arm.
            narrowed = self._generator_return_type(fn, ret)
            if narrowed is not None:
                ret = narrowed
        # A callable return is heap-allocated (`ps_alloc` pair + env), so it
        # escapes the frame safely.
        if class_name is not None and fn.name == "__init__" and tacc(ret, "kind") != "none":
            self.fail(fn, "PS1003", "__init__ returns None")
        return params, ret

    def _subst(self, typ: dict[str, Any], mapping: dict[str, dict[str, Any]], node: ast.AST) -> dict[str, Any]:
        """`_subst_type`, then the optionals and tuple templates it concretized re-formed (issue #412).

        A `T | None` template carries the TypeVar in its `elem`; once the
        TypeVar is bound, the optional is the concrete `opt_<T>` class, which
        `_opt_type` declares on first use. A tuple over a TypeVar carries its
        fields in `tuple_template`; once every TypeVar is concrete, the tuple
        class is declared with the substituted layout.
        """
        return self._concrete_opt(_subst_type(typ, mapping), node)

    def _concrete_opt(self, typ: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        kind = tacc(typ, "kind")
        if kind == "class" and tget(typ, "tuple_template") is not None:
            fields = tacc(typ, "tuple_template")
            if any(_has_typevar(field) for field in fields):
                return typ
            return self._tuple_type(fields, node)
        if kind == "class" and tget(typ, "iterator_template") is not None:
            # The `Iterator[T]` template (issue #1432): once every TypeVar
            # is concrete, the cursor class is declared with the
            # substituted element.
            elem = self._concrete_opt(tacc(typ, "elem"), node)
            return typ if _has_typevar(elem) else self._iter_type(elem, node)
        if kind == "class" and tget(typ, "optional") and tget(typ, "elem") is not None:
            elem = self._concrete_opt(tacc(typ, "elem"), node)
            return typ if _has_typevar(elem) else self._opt_type(elem, node)
        if kind in {"list", "dict", "func"} and not isinstance(typ, dict):
            from pyscriptc.tirserde import node_to_dict

            typ = node_to_dict(typ)
        if kind == "list":
            return {**typ, "elem": self._concrete_opt(tacc(typ, "elem"), node)}
        if kind == "dict":
            formed = {
                **typ,
                "key": self._concrete_opt(tacc(typ, "key"), node),
                "value": self._concrete_opt(tacc(typ, "value"), node),
            }
            self._reject_banned_type(node, formed)
            return formed
        if kind == "func":
            return {
                **typ,
                "params": [self._concrete_opt(param, node) for param in tacc(typ, "params")],
                "return": self._concrete_opt(tacc(typ, "return"), node),
            }
        return typ

    def _reject_banned_type(self, node: ast.AST, typ: dict[str, Any]) -> None:
        if tacc(typ, "kind") == "dict":
            # A TypeVar key (`Mapping[K, V]`, issue #412) is checked once it
            # is bound: `_concrete_opt` refuses a substituted non-int/str key.
            if tacc(tacc(typ, "key"), "kind") not in {"int", "str", "typevar"} and not self._tuple_key_ok(
                tacc(typ, "key")
            ):
                self.fail(node, "PS2002", "dict keys are int or str")
            if tacc(tacc(typ, "value"), "kind") == "bool":
                self.fail(node, "PS2002", "dict values of bool are not lowered")

    def _tuple_key_ok(self, key: dict[str, Any]) -> bool:
        """True when a dict key type is a synthetic tuple the runtime can
        hash field-wise (issue #1368).

        The tuple's fields must each be a scalar the tuple-key record
        carries (int, float, bool, str) or an optional of one of them: an
        optional compares by its tag and its payload, so `(section, None)`
        is a key that equals another `(section, None)`.
        """
        if tacc(key, "kind") != "class":
            return False
        info = self.classes.get(tget(key, "name", ""))
        if info is None or not tget(info, "tuple"):
            return False
        fields = tget(info, "fields", [])
        if not fields:
            return False
        return all(self._tuple_key_field_ok(tacc(field, "type")) for field in fields)

    def _tuple_key_field_ok(self, field: dict[str, Any]) -> bool:
        kind = tget(field, "kind")
        if kind in {"int", "float", "bool", "str"}:
            return True
        if kind == "class" and tget(field, "optional"):
            elem = tget(field, "elem")
            if elem is None:
                return False
            return tget(elem, "kind") in {"int", "float", "bool", "str"}
        return False

    def _annotation(self, node: ast.AST) -> dict[str, Any]:
        if isinstance(node, ast.Name) and node.id in self.tv_subst:
            return self.tv_subst[node.id]
        if isinstance(node, ast.Name) and node.id in self.type_alias_types:
            # A module-level type alias (issue #413): `X: TypeAlias = T`
            # binds the name to the annotation it spells, so an annotation
            # that names the alias lowers as the aliased type. The value
            # reads lazily, so an alias may name a class collected later.
            return self._type_alias_type(node)
        if isinstance(node, ast.Name) and node.id in self.typevars:
            bound = self._typevar_bound(node.id, node)
            if bound is not None:
                return bound
            return _type({"kind": "typevar", "name": node.id})
        if isinstance(node, ast.Name) and node.id in self.newtypes:
            # A phantom type: statically distinct from its base and every
            # other NewType, representation-identical to the base, so the
            # node is the base node carrying the phantom marker.
            return self._phantom_type(node.id)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            opt = self._optional_pipe(node)
            if opt is not None:
                return opt
            return self._union_annotation(node)
        formed = self._typing_annotation(node)
        if formed is not None:
            return formed
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            # A quoted forward reference (issue #413): the text names an
            # annotation the module defines by the time the signature pass
            # runs (every class is collected first), so the string parses
            # and lowers through the ordinary annotation path. One that
            # never resolves keeps the PS1105 fence naming the text.
            return self._forward_ref_annotation(node)
        if isinstance(node, ast.Attribute):
            # `typing.NoReturn` / `typing.Never` (issue #645): the qualified
            # spelling of the bottom type.
            resolved = self._resolve_module(node)
            if resolved is not None and resolved[3] == "erased" and resolved[2] in _NEVER_ALIASES:
                return _type({"kind": "none"})
        if isinstance(node, ast.Name) and node.id in {"int", "float", "bool", "str", "bytes"}:
            return _type({"kind": node.id})
        if isinstance(node, ast.Name) and node.id == "bytearray":
            # The mutable packed byte sequence (issue #2477): its own leaf
            # kind, so unhandled dispatch sites fence rather than leaking
            # bytes or list semantics.
            return _type({"kind": "bytearray"})
        if isinstance(node, ast.Constant) and node.value is None:
            return _type({"kind": "none"})
        if isinstance(node, ast.Name) and (
            node.id in EXCEPTIONS or node.id == "BaseException" or tget(self.classes.get(node.id, {}), "exception")
        ):
            return _type({"kind": "exc"})
        # boxed:begin
        # An island class annotation is its handle type (issue #628): the
        # class lives in the embedded interpreter, and an instance crossed
        # into a compiled local is an opaque handle. Another module's island
        # class annotates the same way, with the defining module in the type
        # name so two modules' same-named classes stay distinct.
        if isinstance(node, ast.Name) and node.id in self.island_classes:
            return _type(island_class_type(node.id))
        floor = self.island_floor_classes.get(node.id) if isinstance(node, ast.Name) else None
        if floor is not None:
            return _type(island_class_type(f"{floor[0]}.{floor[1]}"))
        # boxed:end
        if isinstance(node, ast.Name) and (node.id in self.declared or node.id in self.known_classes):
            name = self.class_aliases.get(node.id, node.id)
            # An IntEnum class is an int at the type level (issue #1314):
            # CPython's IntEnum members are ints, so a slot or a parameter
            # the annotation names takes an int and answers an int. StrEnum
            # and IntFlag answer the same way (issue #451): StrEnum members
            # are strs, IntFlag members are ints (the `|`/`&` subset).
            base = tget(self.classes.get(name, {}), "base") if tget(self.classes.get(name, {}), "enum") else None
            if base == "IntEnum" or base == "IntFlag":
                return _type({"kind": "int"})
            if base == "StrEnum":
                return _type({"kind": "str"})
            return _type({"kind": "class", "name": name})
        handle = self._handle_annotation(node)
        if handle is not None:
            return handle
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "list":
            typ = _type({"kind": "list", "elem": self._any_annotation(node.slice)})
            self._reject_banned_type(node, typ)
            return typ
        if isinstance(node, ast.Name) and node.id == "object":
            # Issue #1226: `object` names a shape — any value at all — and
            # the tagged dynamic value is that shape's only representation.
            # It erases to `dynval` instead of fencing. `Any` keeps the
            # unresolved slot below: a promise the read site must prove.
            return _type({"kind": "dynval"})
        if isinstance(node, ast.Name) and node.id == "Any":
            # Issue #1820: bare `Any` erases to `dynval` like `object`; the
            # other dynamic and structural names keep the fence.
            return _type({"kind": "dynval"})
        if isinstance(node, ast.Name) and node.id in _DYNAMIC_ANNOTATIONS:
            # Issue #781: the dynamic or structural names fence with PS1104.
            # Only a container annotation (dict[K, Any], list[Any]) resolves
            # through the `any` element, because there the shape is known.
            # `object` and bare `Any` resolve above.
            self.fail(node, "PS1104", f"{node.id} is a dynamic or structural type and is not lowered")
        if isinstance(node, ast.Name) and node.id in _BARE_CONTAINER_NAMES:
            return self._bare_container_annotation(node)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "set":
            elem = self._annotation(node.slice)
            if tacc(elem, "kind") not in {"int", "str"}:
                self.fail(node, "PS2002", "set elements are int or str")
            return _type({"kind": "list", "elem": elem, "set": True})
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "tuple":
            return self._tuple_annotation(node)
        aliased = self._aliased_annotation(node)
        if aliased is not None:
            return aliased
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "dict":
            if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
                self.fail(node, "PS1001", "dict annotations are dict[key, value]")
            # Issue #817: the PEP 585 spelling matches the typing-module
            # spelling. The value slot goes through `_any_annotation` like the
            # Dict branch, so `dict[K, Any]` lowers with an unresolved value
            # instead of a PS1104 fence.
            typ = _type(
                {
                    "kind": "dict",
                    "key": self._annotation(node.slice.elts[0]),
                    "value": self._any_annotation(node.slice.elts[1]),
                }
            )
            self._reject_banned_type(node, typ)
            return typ
        named = self._annotation_class(node)
        if named is not None:
            return _type({"kind": "class", "name": named})
        program_class = self._program_class_annotation(node)
        if program_class is not None:
            return program_class
        inst = self._generic_alias_annotation(node)
        if inst is not None:
            return inst
        self._fail_annotation(node)

    def _is_type_alias_stmt(self, stmt: ast.AnnAssign) -> bool:
        """True for a PEP 613 `X: TypeAlias = T` statement (issue #413).

        The annotation is the erased `TypeAlias` name itself, and the value
        is the type the alias spells. Both spellings bind: `from typing
        import TypeAlias` and `from typing_extensions import TypeAlias`.
        """
        node = stmt.annotation
        if isinstance(node, ast.Name):
            return self.type_aliases.get(node.id) == "TypeAlias"
        if isinstance(node, ast.Attribute):
            resolved = self._resolve_module(node)
            return resolved is not None and resolved[3] == "erased" and resolved[2] == "TypeAlias"
        return False

    def _declare_type_alias(self, name: str, value: ast.expr, stmt: ast.AnnAssign) -> None:
        """Bind `name` to the annotation `value` spells (issue #413).

        The alias is annotation-only: it binds a name in the module's
        annotation namespace, never a runtime value. The value is stored as
        its syntax and read lazily, so an alias may name a class defined
        later in the module (the quoted forward-reference spelling covers
        the remaining case). The aliased type is the erased type of the
        expression, so `X: TypeAlias = str | bytes` binds the union's
        first arm and an annotation that names `X` lowers as that arm.
        """
        if name in self.type_alias_types:
            self.fail(stmt, "PS2002", f"{name} is already bound")
        tset(self.type_alias_types, name, value)
        self.declared.add(name)

    def _type_alias_type(self, node: ast.Name) -> dict[str, Any]:
        """The erased type an alias name stands for (issue #413).

        The resolving chain is visited, not recursed into blind: a cycle
        (`A: TypeAlias = "B"`, `B: TypeAlias = "A"`) fences with PS1105
        naming the entry alias instead of exhausting the stack. The chain
        is the set of aliases being resolved right now, so a hop through a
        quoted forward reference (`A: TypeAlias = "B"`) counts too.
        """
        if node.id in self.type_alias_stack:
            self.fail(node, "PS1105", f"the type alias {node.id} is part of a cycle: it names itself back")
        self.type_alias_stack.add(node.id)
        try:
            return self._annotation(self.type_alias_types[node.id])
        finally:
            self.type_alias_stack.discard(node.id)

    def _forward_ref_annotation(self, node: ast.Constant) -> dict[str, Any]:
        """`'Node'` parses and lowers as the annotation it spells (issue #413).

        CPython defers the text to module end; the signature pass already
        runs there (every class body is collected before the first
        signature lowers), so the quoted name resolves through the same
        tables the unquoted spelling uses. A parse failure or a name the
        module never defines keeps the PS1105 fence, naming the text —
        the quoted spelling never becomes a value and never silently
        widens: a form the parse cannot read is refused, not guessed.
        """
        text = node.value
        try:
            parsed = ast.parse(text, mode="eval")
        except SyntaxError:
            self.fail(node, "PS1105", f"the forward reference {text!r} does not parse as an annotation")
        body = parsed.body
        if isinstance(body, ast.Constant) and isinstance(body.value, str):
            # `'N'` inside `'N'` quotes a string, not a type.
            self.fail(node, "PS1105", f"the forward reference {text!r} quotes a string, not a type")
        try:
            return self._annotation(body)
        except Fence as exc:
            if exc.code == "PS1106":
                self.fail(node, "PS1105", f"the forward reference {text!r} never resolves: no definition by module end")
            raise

    def _union_annotation(self, node: ast.BinOp) -> dict[str, Any]:
        """A multi-arm union annotation.

        Class-only unions keep the direct tagged record of issue #1677. A
        scalar or mixed union is a closed tagged cell (`kind` `union`): the
        representation stores the original arm value, never a dynval copy,
        so narrowing preserves both object identity and the arm's static
        container type.
        """
        return self._union_tagged_or_erased(self._union_arms(node), node)

    def _union_tagged_or_erased(self, arms: list[ast.expr], node: ast.AST) -> dict[str, Any]:
        """The tagged sum when every arm is a lowered class, the first arm otherwise.

        Shared by the `A | B` spelling and the `Union[A, B]` one: both mean
        the same type, so both spellings answer it. Every arm must annotate
        before the tagged sum can form, but an arm the subset cannot
        resolve (a subscripted stdlib shell, say) is not a fence: the union
        keeps the erasure the first arm spelled before #1677, so real-world
        signatures like `str | os.PathLike[str]` compile exactly as they
        did. The caught-fence list restores too: a failed arm probe must
        not poison the enclosing compile.
        """
        caught_len = len(self.caught)
        try:
            types = [self._annotation(arm) for arm in arms]
        except Fence:
            del self.caught[caught_len:]
            return self._annotation(arms[0])
        unique_types = []
        seen_keys = set()
        for typ in types:
            key = type_key(typ)
            if key not in seen_keys:
                seen_keys.add(key)
                unique_types.append(typ)
        types = unique_types
        if len(types) == 1:
            return types[0]
        if len(types) >= 2 and all(
            tacc(typ, "kind") == "class"
            and not tget(typ, "optional")
            and not tget(typ, "union")
            and not self._tuple_arm(typ)
            for typ in types
        ):
            # Discriminated unions (issue #1677): a union of model classes is
            # a tagged sum, not an erasure. The cell is a synthetic class with
            # a `_tag` arm index and a `_val` payload - uniform because every
            # class value is a pointer at the LLVM level.
            return self._union_type(types, node)
        return self._mixed_union_type(types, node)

    def _mixed_union_type(self, arms: list[dict[str, Any]], node: ast.AST) -> dict[str, Any]:
        """The closed tagged union for scalar or mixed arms.

        The payload is the original value: scalars ride the cell's integer
        word, str/bytes their buffer prefix, and every heap object its
        pointer. That representation is why a parameterized list or dict arm
        can narrow back to its exact static type; no dynval copy ever
        intervenes. Arms outside the isinstance-testable lowered types stay
        erased rather than smuggling an uninspectable value into the sum.
        """
        supported = {"bool", "int", "float", "str", "bytes", "list", "dict", "class"}
        if len(arms) < 2 or any(
            tacc(typ, "kind") not in supported
            or tget(typ, "optional")
            or tget(typ, "union")
            or tget(typ, "set")
            or (tacc(typ, "kind") == "class" and self._tuple_arm(typ))
            for typ in arms
        ):
            return arms[0]
        keyed = sorted(arms, key=type_key)
        keys = [type_key(typ) for typ in keyed]
        if len(set(keys)) != len(keys):
            self.fail(node, "PS1103", "a union's arms must be distinct types")
        label = " | ".join(_show(typ) for typ in keyed)
        return _type({"kind": "union", "label": label, "union": True, "arms": keyed})

    def _tuple_arm(self, typ: dict[str, Any]) -> bool:
        """Whether a class-shaped arm is the synthetic tuple record.

        The tuple fact lives on the class declaration, not on the type
        dict the annotation returns, so the union arm check must consult
        the table. Tuples stay outside mixed unions because the subset has
        no runtime `isinstance(x, tuple)` proof for them.
        """
        if tget(typ, "tuple") or tget(typ, "tuple_template") is not None:
            return True
        info = self.classes.get(str(tget(typ, "name") or ""))
        return bool(info is not None and tget(info, "tuple"))

    def _union_type(self, arms: list[dict[str, Any]], node: ast.AST) -> dict[str, Any]:
        """Declare or reuse the tagged-sum class for a union of class arms (issue #1677).

        The arms sort by class name so `Cat | Dog` and `Dog | Cat` spell one
        type. The payload field carries the first arm purely for typing; the
        representation is uniform across arms because class values are
        pointers, so a store of any arm is layout-correct.
        """
        keyed = sorted(arms, key=lambda typ: str(tget(typ, "name") or ""))
        names = [str(tget(typ, "name") or "") for typ in keyed]
        if len(set(names)) != len(names):
            self.fail(node, "PS1103", "a union's arms must be distinct classes")
        name = "union_" + "_".join(names)
        label = " | ".join(str(tget(typ, "name") or "?") for typ in keyed)
        existing = self.classes.get(name)
        if existing is None:
            if name in self.declared:
                self.fail(node, "PS2002", f"{name} clashes with a union type")
            tset(
                self.classes,
                name,
                {
                    "fields": [
                        {"name": "_tag", "type": _type({"kind": "int"})},
                        {"name": "_val", "type": keyed[0]},
                    ],
                    "methods": {},
                    "synthetic": True,
                    "union": True,
                    "arms": keyed,
                },
            )
            self.declared.add(name)
        elif not tget(existing, "union"):
            self.fail(node, "PS2002", f"{name} clashes with a union type")
        return _type({"kind": "class", "name": name, "label": label, "union": True, "arms": keyed})

    def _erased_union(self, arms: list[ast.expr], node: ast.AST) -> dict[str, Any]:
        """The erased type of a `Union[...]` spelling: its first arm (issue #413)."""
        return self._annotation(arms[0])

    def _union_arms(self, node: ast.AST) -> list[ast.expr]:
        """The arms of a `|` union, left to right."""
        arms: list[ast.expr] = []
        pending: list[ast.AST] = [node]
        while pending:
            cur = pending.pop(0)
            if isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.BitOr):
                pending = [cur.left, *pending, cur.right]
            else:
                arms.append(cur)
        return arms

    def _any_annotation(self, node: ast.AST) -> dict[str, Any]:
        """The value slot of an Any container annotation (issue #781).

        A concrete type annotates through unchanged. Bare `Any` resolves to
        the tagged dynamic value inside a container, the same representation
        `object` already carries (issues #1226 and #2540): writes box into a
        tagged cell, dynamic reads dispatch on the tag, and a concrete read
        projects through a runtime tag test. The structural names
        (Protocol, TypeVar, Callable and friends) keep their own fence:
        they describe a shape, not a dynamic value.
        """
        if isinstance(node, ast.Name) and node.id == "Any":
            return _type({"kind": "dynval"})
        if isinstance(node, ast.Name) and node.id == "object":
            return _type({"kind": "dynval"})
        if isinstance(node, ast.Name) and node.id in _DYNAMIC_ANNOTATIONS:
            self.fail(node, "PS1104", f"{node.id} is a dynamic or structural type and is not lowered")
        return self._annotation(node)

    def _bare_container_annotation(self, node: ast.Name) -> dict[str, Any]:
        """A bare `list`, `dict` or `set` annotation (issue #483).

        The container's shape is known; its element slots take the
        unresolved `any` kind `list[Any]` and `dict[K, Any]` already spell
        (issue #781), so the bare spelling is never a silent Any: a local's
        slots pin from the body's mutations through the accumulated-type
        inference an unannotated `x = []` gets, a concrete initializer
        satisfies the annotation, and a read nothing proves keeps its
        PS1107 fence. `dict` pins the key to str when the body proves no
        key type — the map ABI keeps no room for an unresolved key kind —
        and a body's int-keyed writes still pin a concrete `dict[int, V]`
        through the same scan. `tuple` keeps its PS1106 fence: a tuple's
        shape is its arity and the bare name carries none.
        """
        if node.id == "dict":
            return _type({"kind": "dict", "key": {"kind": "str"}, "value": {"kind": _UNRESOLVED_KIND}})
        if node.id == "set":
            return _type({"kind": "list", "elem": {"kind": _UNRESOLVED_KIND}, "set": True})
        return _type({"kind": "list", "elem": {"kind": _UNRESOLVED_KIND}})

    def _fail_annotation(self, node: ast.AST) -> NoReturn:
        """Fence an annotation the subset does not lower, with the code that names why."""
        text = ast.unparse(node)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            self.fail(node, "PS1105", f"the forward reference {text} is not lowered")
        if isinstance(node, ast.Subscript):
            self.fail(node, "PS1103", f"the generic annotation {text} is not lowered")
        tail = text.rsplit(".", 1)[-1]
        if tail in _DYNAMIC_ANNOTATIONS:
            self.fail(node, "PS1104", f"{text} is a dynamic or structural type and is not lowered")
        if isinstance(node, (ast.Name, ast.Attribute)):
            self.fail(node, "PS1106", f"the annotation {text} names a type that is not lowered")
        self.fail(node, "PS1001", "this annotation is not in the lowered subset")

    def _generic_alias_annotation(self, node: ast.AST) -> dict[str, Any] | None:
        """`Box[int]` on a user `class Box(Generic[T])`: instantiate the class
        at the argument types; the annotation resolves to `Box_int`."""
        if not isinstance(node, ast.Subscript) or not isinstance(node.value, ast.Name):
            return None
        info = self.classes.get(node.value.id)
        if info is None or not tget(info, "typevars"):
            return None
        elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        args = [self._annotation(elt) for elt in elts]
        name = self._instantiate_class(node.value.id, args, node)
        return _type({"kind": "class", "name": name})

    def _aliased_annotation(self, node: ast.AST) -> dict[str, Any] | None:
        if not isinstance(node, ast.Subscript):
            return None
        alias = self._annotation_alias(node.value)
        if alias in {"Match", "Pattern"}:
            # typeshed spells re.Match/re.Pattern generic in the string type;
            # the engine's Match and Pattern records already carry that one
            # surface, so the argument erases.
            return _type({"kind": "class", "name": alias})
        if alias == "Deque":
            elem = self._annotation(node.slice)
            if tacc(elem, "kind") == "bool":
                self.fail(node, "PS2002", "list[bool] is not lowered")
            return _type({"kind": "class", "name": "Deque", "elem": elem})
        if alias == "Task":
            # `asyncio.Task[T]`: the task handle carries the coroutine's
            # result type, so `await task` reads the right shape.
            elem = self._annotation(node.slice)
            return _type({"kind": "class", "name": "Task", "elem": elem})
        if alias == "ConcurrentFuture":
            # `concurrent.futures.Future[T]`: the reverse bridge's future
            # carries the coroutine result type the same way a task does.
            elem = self._annotation(node.slice)
            return _type({"kind": "class", "name": "ConcurrentFuture", "elem": elem})
        if alias == "OrderedDict":
            if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
                self.fail(node, "PS1001", "OrderedDict annotations are OrderedDict[key, value]")
            typ = _type(
                {
                    "kind": "dict",
                    "key": self._annotation(node.slice.elts[0]),
                    "value": self._any_annotation(node.slice.elts[1]),
                    # `ordered` marks the dict for the OrderedDict repr and the
                    # order-sensitive fences; it is not part of the type key.
                    "ordered": True,
                }
            )
            self._reject_banned_type(node, typ)
            return typ
        if alias == "Counter":
            # `counter` marks the dict so a `c[k]` read yields 0 on a miss.
            typ = _type(
                {"kind": "dict", "key": self._annotation(node.slice), "value": {"kind": "int"}, "counter": True}
            )
            self._reject_banned_type(node, typ)
            return typ
        if alias == "defaultdict":
            # `defaultdict` marks the dict so a `d[k]` miss inserts a fresh
            # default (the zero of the value type) before the read.
            if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
                self.fail(node, "PS1001", "defaultdict annotations are defaultdict[key, value]")
            typ = _type(
                {
                    "kind": "dict",
                    "key": self._annotation(node.slice.elts[0]),
                    "value": self._annotation(node.slice.elts[1]),
                    "defaultdict": True,
                }
            )
            self._reject_banned_type(node, typ)
            return typ
        if alias == "Popen":
            # `subprocess.Popen[str]` is the text-mode handle (issue #1344):
            # its pipes read and write str. `Popen[bytes]` is the bare
            # handle; any other argument has no lowering.
            arg = node.slice
            if isinstance(arg, ast.Name) and arg.id == "str":
                return _type({"kind": "class", "name": "PopenText"})
            if isinstance(arg, ast.Name) and arg.id == "bytes":
                return _type({"kind": "class", "name": "Popen"})
            self.fail(node, "PS1103", f"the generic annotation {ast.unparse(node)} is not lowered")
        if alias == "Queue":
            # The queue record holds element-sized slots, so the annotation
            # carries the element type the way a deque annotation does.
            elem = self._annotation(node.slice)
            if tacc(elem, "kind") == "bool":
                self.fail(node, "PS2002", "list[bool] is not lowered")
            return _type({"kind": "class", "name": "Queue", "elem": elem})
        if alias == "AsyncQueue":
            # `asyncio.Queue[T]`: the same element-sized slots as the sync
            # queue, on the asyncio record.
            elem = self._annotation(node.slice)
            if tacc(elem, "kind") == "bool":
                self.fail(node, "PS2002", "list[bool] is not lowered")
            return _type({"kind": "class", "name": "AsyncQueue", "elem": elem})
        return None

    def _handle_annotation(self, node: ast.AST) -> dict[str, Any] | None:
        """The IR type of a manifest handle annotation, or None.

        A handle is named two ways: imported (`from demo import Conn`, bound
        as a `handle` binding) or qualified (`demo.Conn`, an attribute of a
        manifest module). Both lower to the opaque `class` type the emitter
        rides as a `ptr` (issue #224).
        """
        if isinstance(node, ast.Name):
            binding = self.bindings.get(node.id)
            if binding is not None and binding.kind == "handle":
                return _type(handle_type(binding.attr))
            return None
        if isinstance(node, ast.Attribute):
            resolved = self._resolve_module(node)
            if resolved is None:
                return None
            _dotted, module, member, status = resolved
            if status not in {"lowered", "value"}:
                return None
            manifest = self._ffi_module(module)
            if manifest is None or manifest.handle(member) is None:
                return None
            return _type(handle_type(member))
        return None

    def _annotation_class(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            binding = self.bindings.get(node.id)
            if binding is None:
                return None
            return alias_name(binding.module, binding.attr)
        if isinstance(node, ast.Attribute):
            resolved = self._resolve_module(node)
            if resolved is None:
                return None
            if resolved[3] == "erased":
                return _IO_HANDLES.get(resolved[2])
            return alias_name(resolved[1], resolved[2])
        return None

    def _program_class_annotation(self, node: ast.AST) -> dict[str, Any] | None:
        """`mod.Thing` naming a class export of the program's own tree (#1242).

        The call path (`mod.Thing(...)`, `mod.greet(t)`) resolves a member of
        a program module through the package export table (status `pkg`),
        which the plain-name form reaches through the from-import binding and
        the qualified call reaches through `_pkg_item`. The annotation
        checker had no `pkg` branch, so the same class fenced with PS1106
        when the type was spelled through the module. This resolves the
        spelling through the same table the call path uses and installs the
        export (`_install_class_export`), so the consumer's class record is
        the defining module's and the annotation's type is the class's name.
        None when the chain is not a program-module class: every other
        branch keeps its own resolution.
        """
        if not isinstance(node, ast.Attribute):
            return None
        resolved = self._resolve_module(node)
        if resolved is None or resolved[3] != "pkg":
            return None
        _dotted, module, member, _status = resolved
        item = self._export_lookup(module, member)
        if item is None or tget(item, "kind") != "class":
            return None
        if tget(item, "island"):
            # boxed:begin
            # The defining module planned the class for its own island floor
            # (issue #628): the annotation is the cross-module handle type,
            # keyed by the defining module so two modules' same-named
            # classes stay distinct.
            owner = str(tget(item, "module") or module)
            return _type(island_class_type(f"{owner}.{member}"))
            # boxed:end
        name = str(tacc(item, "name"))
        pending: list[Fence] = []
        self._install_class_export(member, item, node, pending, module)
        if pending:
            raise pending[0]
        return _type({"kind": "class", "name": name})

    def _annotation_alias(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            binding = self.bindings.get(node.id)
            if binding is None:
                return None
            if binding.module == "collections" and binding.attr == "deque":
                return "Deque"
            if binding.module == "collections" and binding.attr == "OrderedDict":
                return "OrderedDict"
            if binding.module == "collections" and binding.attr == "Counter":
                return "Counter"
            if binding.module == "collections" and binding.attr == "defaultdict":
                return "defaultdict"
            if binding.module == "queue" and binding.attr in {"Queue", "LifoQueue", "SimpleQueue"}:
                return "Queue"
            if binding.module == "asyncio" and binding.attr in {"Lock", "Event", "Semaphore", "TaskGroup"}:
                return alias_name(binding.module, binding.attr)
            if binding.module == "asyncio" and binding.attr == "Queue":
                return "AsyncQueue"
            return alias_name(binding.module, binding.attr)
        if isinstance(node, ast.Attribute):
            resolved = self._resolve_module(node)
            if resolved is None or resolved[3] != "lowered":
                return None
            if resolved[1] == "collections" and resolved[2] == "deque":
                return "Deque"
            if resolved[1] == "collections" and resolved[2] == "OrderedDict":
                return "OrderedDict"
            if resolved[1] == "collections" and resolved[2] == "Counter":
                return "Counter"
            if resolved[1] == "collections" and resolved[2] == "defaultdict":
                return "defaultdict"
            if resolved[1] == "queue" and resolved[2] in {"Queue", "LifoQueue", "SimpleQueue"}:
                return "Queue"
            if resolved[1] == "subprocess" and resolved[2] == "Popen":
                return "Popen"
            if resolved[1] == "asyncio" and resolved[2] == "Task":
                return "Task"
            if resolved[1] == "concurrent.futures" and resolved[2] == "Future":
                return "ConcurrentFuture"
            if resolved[1] == "asyncio" and resolved[2] in {"Lock", "Event", "Semaphore", "TaskGroup"}:
                return alias_name(resolved[1], resolved[2])
            if resolved[1] == "asyncio" and resolved[2] == "Queue":
                return "AsyncQueue"
            if resolved[1] == "asyncio" and resolved[2] in {"StreamReader", "StreamWriter"}:
                # The asyncio stream handles (issue #1281): the reader and
                # the writer share one runtime record, the class value is
                # the record pointer.
                return resolved[2]
            if resolved[1] == "asyncio" and resolved[2] == "Server":
                # The asyncio server handle (issue #1281, slice 2): the
                # listening socket and the callback pair live in the
                # runtime record, the class value is its pointer.
                return resolved[2]
            if resolved[1] == "asyncio.subprocess" and resolved[2] == "Process":
                # The async subprocess handle (issue #1224): the runtime
                # owns the child, the class value is the record pointer.
                return "AsyncProcess"
            if resolved[1] == "re" and resolved[2] in {"Match", "Pattern"}:
                return resolved[2]
        return None

    def _typing_annotation(self, node: ast.AST) -> dict[str, Any] | None:
        # `-> NoReturn` / `-> Never` (issue #645): the function never returns
        # a value to its caller. The IR has no bottom type, so the signature
        # carries `none`: callers read no result, and the body's exit (a
        # raise or an exit call) is what actually ends the process.
        if isinstance(node, ast.Name) and node.id in _NEVER_ALIASES:
            return _type({"kind": "none"})
        if isinstance(node, ast.Name) and node.id in self.type_aliases:
            alias = self.type_aliases[node.id]
            if alias in _NEVER_ALIASES:
                return _type({"kind": "none"})
            handle = _IO_HANDLES.get(alias)
            if handle is not None:
                return _type({"kind": "class", "name": handle})
            if alias == "Any":
                # Bare `Any` erases to the tagged dynamic value the way
                # `object` does (issue #1820): the pass-through uses compile
                # end to end, and the operations fence exactly where they
                # fence for `object` — nothing that compiled before stops.
                return _type({"kind": "dynval"})
            code = "PS1104" if alias in _DYNAMIC_ANNOTATIONS else "PS1103"
            self.fail(node, code, f"{alias} is not a lowered type in the IR")
        if not isinstance(node, ast.Subscript):
            return None
        alias = self._typing_alias(node.value)
        if alias is None:
            return None
        if alias == "IO":
            handle = _io_parameter(node.slice)
            if handle is None:
                self.fail(node, "PS1001", "IO is not a lowered type in the IR")
            return _type({"kind": "class", "name": handle})
        if alias in _LIST_FORMS:
            typ = _type({"kind": "list", "elem": self._any_annotation(node.slice)})
            self._reject_banned_type(node, typ)
            return typ
        if alias in _SET_FORMS:
            elem = self._annotation(node.slice)
            if tacc(elem, "kind") not in {"int", "str"}:
                self.fail(node, "PS2002", "set elements are int or str")
            return _type({"kind": "list", "elem": elem, "set": True})
        if alias in _DICT_FORMS:
            if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) != 2:
                self.fail(node, "PS1001", "Dict annotations are Dict[key, value]")
            typ = _type(
                {
                    "kind": "dict",
                    "key": self._annotation(node.slice.elts[0]),
                    "value": self._any_annotation(node.slice.elts[1]),
                }
            )
            self._reject_banned_type(node, typ)
            return typ
        if alias == "Callable":
            if (
                not isinstance(node.slice, ast.Tuple)
                or len(node.slice.elts) != 2
                or not isinstance(node.slice.elts[0], ast.List)
            ):
                self.fail(node, "PS1001", "Callable annotations are Callable[[args], ret]")
            params = [self._annotation(arg) for arg in node.slice.elts[0].elts]
            ret = self._annotation(node.slice.elts[1])
            return _type({"kind": "func", "params": params, "return": ret})
        if alias == "Tuple":
            return self._tuple_annotation(node)
        if alias == "Iterable" or alias == "Sequence":
            typ = _type({"kind": "list", "elem": self._annotation(node.slice)})
            self._reject_banned_type(node, typ)
            return typ
        if alias == "Iterator":
            return self._iter_type(self._annotation(node.slice), node)
        if alias == "Generator":
            return self._generator_annotation(node)
        if alias in {"AsyncIterator", "AsyncIterable"}:
            return self._aiter_type(self._annotation(node.slice), node)
        if alias == "AsyncGenerator":
            # `AsyncGenerator[T, S]` in a parameter or local position: with a
            # non-none send type the consumer may `asend`, so the synthetic
            # carries the send field in its declared prefix (`_agen_type`);
            # a none send type never crosses a value, so the spelling lowers
            # to the plain iterator protocol type exactly like AsyncIterator.
            elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if len(elts) != 2:
                self.fail(node, "PS1001", "AsyncGenerator is AsyncGenerator[T, S]")
            send_t = self._annotation(elts[1])
            if tget(send_t, "kind") == "none":
                return self._aiter_type(self._annotation(elts[0]), node)
            return self._agen_type(self._annotation(elts[0]), send_t, node)
        if alias in _UNWRAP_FORMS:
            inner = node.slice
            if alias == "Annotated":
                if isinstance(inner, ast.Tuple) and inner.elts:
                    inner = inner.elts[0]
                else:
                    self.fail(node, "PS1001", "Annotated needs a type")
            return self._annotation(inner)
        if alias == "Literal":
            # Literal is inert at runtime in CPython, and the IR has no
            # value-set type: the spelling lowers as the base scalar of its
            # constant arms. The set itself survives only where a consumer
            # reads it statically - the dataclass field entry, where the
            # validation generator checks membership (issue #1666).
            values = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            kinds = set()
            for value in values:
                if not isinstance(value, ast.Constant) or not isinstance(value.value, (str, int, bool)):
                    self.fail(node, "PS2002", "Literal arms are str, int or bool constants")
                kinds.add("bool" if isinstance(value.value, bool) else type(value.value).__name__)
            if len(kinds) != 1:
                self.fail(node, "PS2002", "Literal arms mix types")
            return _type({"kind": kinds.pop()})
        if alias == "Optional":
            return self._opt_type(self._annotation(node.slice), node)
        if alias == "Union":
            parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if len(parts) == 2:
                for i, part in enumerate(parts):
                    if isinstance(part, ast.Constant) and part.value is None:
                        return self._opt_type(self._annotation(parts[1 - i]), node)
            if any(isinstance(part, ast.Constant) and part.value is None for part in parts):
                rest = [part for part in parts if not (isinstance(part, ast.Constant) and part.value is None)]
                union = self._union_tagged_or_erased(rest, node)
                if tget(union, "union"):
                    return self._opt_type(union, node)
                self.fail(node, "PS1102", "an optional union with an unsupported arm is not in the IR")
            # A multi-arm union without a `None` arm means exactly what the
            # `A | B` spelling means: the tagged sum when every arm is a
            # lowered class, the first arm's erasure otherwise.
            return self._union_tagged_or_erased(parts, node)
        self.fail(node, "PS1103", f"{alias} is not a lowered type in the IR")

    def _typing_alias(self, node: ast.AST) -> str | None:
        if isinstance(node, ast.Name):
            if node.id in self.type_aliases:
                return self.type_aliases[node.id]
            implicit = node.id in self._IMPLICIT_ITER_FORMS or node.id in self.checking_aliases
            if implicit and node.id not in self.classes and node.id not in self.declared:
                return self.checking_aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            resolved = self._resolve_module(node)
            if resolved is not None and resolved[3] == "erased":
                return resolved[2]
        return None

    def _literal_values(self, node: ast.AST) -> list[Any] | None:
        """The constant arms of a `Literal[...]` annotation, or None when the
        annotation is not Literal-shaped. Handles the bare spelling and the
        `Annotated[Literal[...], ...]` composition."""
        target = node
        if isinstance(node, ast.Subscript) and self._typing_alias(node.value) == "Annotated":
            inner = node.slice
            if isinstance(inner, ast.Tuple) and inner.elts:
                target = inner.elts[0]
        if not isinstance(target, ast.Subscript):
            return None
        if self._typing_alias(target.value) != "Literal":
            return None
        values = target.slice.elts if isinstance(target.slice, ast.Tuple) else [target.slice]
        out: list[Any] = []
        for value in values:
            if not isinstance(value, ast.Constant):
                return None
            out.append(value.value)
        return out

    def _annotated_metadata(self, node: ast.AST) -> list[dict[str, Any]]:
        """The statically analyzable metadata of an `Annotated[T, ...]` annotation.

        The unwrap in `_typing_annotation` discards the metadata for typing
        purposes (CPython does the same at runtime); this helper recovers it
        for the consumers that carry it into the IR — validation constraints
        ride annotations, so a model field spelled `Annotated[int, Field(ge=0)]`
        must not lose the constraint (epic #1659, slice 1). Every entry is a
        closed static form: a constant, a dotted reference, or a call over
        constant arguments. A form the compiler cannot read statically records
        `{"form": "opaque"}` rather than vanishing, so a later consumer can
        fence the constraint instead of silently validating too leniently.
        Returns [] when the annotation is not Annotated-shaped.
        """
        if not isinstance(node, ast.Subscript):
            return []
        alias = self._typing_alias(node.value)
        if alias != "Annotated":
            return []
        inner = node.slice
        if not isinstance(inner, ast.Tuple) or len(inner.elts) < 2:
            return []
        return [self._annotated_meta_entry(elt) for elt in inner.elts[1:]]

    def _annotated_meta_entry(self, node: ast.expr) -> dict[str, Any]:
        if isinstance(node, ast.Call):
            name = self._meta_dotted(node.func)
            if name is None:
                return {"form": "opaque"}
            args: list[dict[str, Any]] = []
            kwargs: dict[str, Any] = {}
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    return {"form": "opaque"}
                folded = self._meta_const(arg)
                if folded is _META_OPAQUE:
                    dotted_arg = self._meta_dotted(arg)
                    if dotted_arg is None:
                        return {"form": "opaque"}
                    args.append({"$ref": dotted_arg})
                else:
                    args.append(folded)
            for keyword in node.keywords:
                if keyword.arg is None:
                    return {"form": "opaque"}
                folded = self._meta_const(keyword.value)
                if folded is _META_OPAQUE:
                    return {"form": "opaque"}
                kwargs[keyword.arg] = folded
            return {"form": "call", "name": name, "args": args, "kwargs": kwargs}
        dotted = self._meta_dotted(node)
        if dotted is not None:
            return {"form": "ref", "name": dotted}
        folded = self._meta_const(node)
        if folded is not _META_OPAQUE:
            return {"form": "const", "value": folded}
        return {"form": "opaque"}

    def _meta_dotted(self, node: ast.expr) -> str | None:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            base = self._meta_dotted(node.value)
            if base is not None:
                return base + "." + node.attr
        return None

    def _meta_const(self, node: ast.expr) -> Any:
        """The closed constant value of a metadata argument, or _META_OPAQUE.

        The algebra is the compile-time evaluator's (issue #1773): literals
        pass through exactly as they always have, and operator expressions
        over them — `Field(ge=2**10)`, `Field(lt=1024 * 1024)` — fold under
        the same semantics the other fold positions use. Metadata carries no
        scope resolution: a name stays opaque, as before.
        """
        value = evaluate_ast(node)
        if value is MISSING:
            return _META_OPAQUE
        if isinstance(value, (int, float, str, bool, bytes)) or value is None:
            return value
        return _META_OPAQUE

    def _synthetic_classes(self, seen: set[str], deferred_only: bool = False) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        # The island group: the group's bootstrap defines the module's names
        # in CPython, so a class the island unit declares itself (a namedtuple
        # that shadows a stdlib type, say) is the island's, not the merged
        # native table's — emitting it would collide with the stdlib class of
        # the same name in the other modules. The stdlib synthetics stay:
        # they are program-wide and identical across modules.
        skip_island = self._boxed_island_unit
        for name, info in self.classes.items():
            if name in seen or not tget(info, "synthetic"):
                continue
            if skip_island and tget(info, "namedtuple"):
                continue
            # A deferred class (the argparse Namespace) grows fields while
            # the statements lower, so only the closing pass emits it.
            if deferred_only != bool(tget(info, "deferred")):
                continue
            record = {
                "name": name,
                "fields": tacc(info, "fields"),
                "methods": [],
                "span": {"file": self.filename, "line": 1, "col": 1, "endLine": 1, "endCol": 1},
            }
            if tget(info, "exception"):
                tset(record, "exception", True)
                tset(record, "exc_code", tacc(info, "exc_code"))
                tset(record, "exc_parent", tget(info, "exc_parent", tacc(EXCEPTIONS, "Exception")))
            if tget(info, "union"):
                # The tagged-sum identity (issue #1677): the emitter reads
                # the discriminator table off these keys, so the synthetic
                # record keeps them past the fixed-schema copy.
                tset(record, "union", True)
                tset(record, "arms", tacc(info, "arms"))
            found.append(record)
        return found

    def _tuple_annotation(self, node: ast.Subscript) -> dict[str, Any]:
        elts = list(node.slice.elts) if isinstance(node.slice, ast.Tuple) else [node.slice]
        if any(_ellipsis_const(elt) for elt in elts):
            # tuple[T, ...] is a homogeneous sequence of zero or more T. That is the
            # list[T] struct.unpack already returns. A synthetic class would be a new
            # shape. Mixed or nested ellipsis stays the current fence.
            if len(elts) == 2 and _ellipsis_const(elts[1]) and not _node_has_ellipsis(elts[0]):
                elem = self._annotation(elts[0])
                if _has_typevar(elem):
                    # `tuple[T, ...]` is the homogeneous shape (a list at the
                    # IR), but the argument may be a fixed tuple; the marker
                    # lets `_unify` bind T from either (issue #412). The raw
                    # dict passes through: the typed record has no marker.
                    return {"kind": "list", "elem": elem, "tuple_var": True}
                typ = _type({"kind": "list", "elem": elem})
                self._reject_banned_type(node, typ)
                return typ
            self.fail(node, "PS1001", "tuple[T, ...] is not in the IR")
        if len(elts) < 1:
            self.fail(node, "PS1001", "tuples need at least one field")
        return self._tuple_type([self._annotation(elt) for elt in elts], node)

    def _tuple_type(self, fields: list[dict[str, Any]], node: ast.AST) -> dict[str, Any]:
        if any(tacc(field, "kind") == "func" for field in fields):
            self.fail(node, "PS2002", "callable members are not lowered")
        if any(_has_typevar(field) for field in fields):
            # A tuple over a TypeVar (issue #412) is a template, like the
            # `T | None` optional: no record is declared at the signature
            # (a typevar field has no layout); the specialized tuple class
            # is declared per call site once the TypeVar is concrete.
            # The template stays a plain dict: the typed type record cannot
            # carry the field list, and the template never reaches the IR
            # (the substitution re-forms the concrete tuple class first).
            label = "tuple[" + ", ".join(_show(field) for field in fields) + "]"
            slug = "tuple_" + str(len(fields)) + "_" + "_".join(_type_slug(field) for field in fields)
            return {"kind": "class", "name": slug, "label": label, "tuple_template": fields}
        label = "tuple[" + ", ".join(_show(field) for field in fields) + "]"
        name = "tuple_" + str(len(fields)) + "_" + "_".join(_type_slug(field) for field in fields)
        existing = self.classes.get(name)
        if existing is None:
            if name in self.declared:
                self.fail(node, "PS2002", f"{name} clashes with a tuple type")
            tset(
                self.classes,
                name,
                {
                    "fields": [{"name": f"_{index}", "type": field} for index, field in enumerate(fields)],
                    "methods": {},
                    "synthetic": True,
                    "tuple": True,
                },
            )
            self.declared.add(name)
        elif not tget(existing, "tuple"):
            self.fail(node, "PS2002", f"{name} clashes with a tuple type")
        return _type({"kind": "class", "name": name, "label": label})

    def _generator_annotation(self, node: ast.Subscript) -> dict[str, Any]:
        """`Generator[T, S, R]` as a value annotation is the iterator cursor
        over T: the send and return types stay with the generator's own
        signature, and a local of this type holding a generator frame keeps
        the frame type (`_narrows_to_generator`)."""
        if not isinstance(node.slice, ast.Tuple) or not 1 <= len(node.slice.elts) <= 3:
            self.fail(node, "PS1001", "Generator is Generator[T] or Generator[T, S, R]")
        return self._iter_type(self._annotation(node.slice.elts[0]), node)

    def _iter_type(self, elem: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        """`Iterator[T]` / the `iter()` value: the runtime iterator shell
        over the materialized sequence (the R24 model - the elements are
        computed up front; the shell only tracks position)."""
        self._reject_banned_type(node, _type({"kind": "list", "elem": elem}))
        name = f"iter_{_type_slug(elem)}"
        if _has_typevar(elem):
            # Issue #1432: `Iterator[T]` over a TypeVar is a template, like
            # the `T | None` optional: no class is declared for it (a
            # TypeVar field has no layout); `_subst` re-forms the concrete
            # cursor per instantiation. The typevar field would otherwise
            # emit a class record the IR validator refuses (PS0001).
            return _type({"kind": "class", "name": name, "elem": elem, "iterator_template": True})
        # The iterator shell retype (the layout spike's step 1): the iter
        # state is a first-class runtime object - rc word, the retained
        # sequence, the scalar cursor - instead of a synthetic class
        # instance. The shell rides the mir lane's shell counting exactly
        # like a list or dict does: construction provenance, borrow
        # positions, the type-directed teardown. No user-visible layout
        # contract exists, so nothing outside the iterator lowering ever
        # names the fields.
        return _type({"kind": "iter", "elem": elem})

    def _aiter_type(self, elem: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        """`AsyncIterator[T]`/`AsyncIterable[T]`/`AsyncGenerator[T, S]` outside an
        async generator's own return annotation: the synthetic protocol type an
        async generator frame binds across a unit boundary.

        Unlike the sync `Iterator[T]` cursor there is no materialized record —
        an async generator exists for lazy asynchronous production, so the
        value crossing the boundary is the frame itself. The synthetic class
        declares exactly the prefix every async generator frame pins (state,
        task, result, throw, yready — fields 0 through 4), so a consumer's
        field reads compute the right offsets through the ordinary machinery,
        and the await expansion drives the frame generically through the
        runtime poll. The class is never constructed: it exists so the type
        and the layout have a name. Acceptance of a real frame where this
        type is expected is `_accepts_protocol`'s aiter arm."""
        name = f"coro.aiter.{_type_slug(elem)}"
        existing = self.classes.get(name)
        if existing is None:
            if name in self.declared:
                self.fail(node, "PS2002", f"{name} clashes with an async iterator type")
            tset(
                self.classes,
                name,
                {
                    "fields": [
                        {"name": STATE, "type": {"kind": "int"}},
                        {"name": TASK, "type": dict(_RESUME_FUNC)},
                        {"name": RESULT, "type": elem},
                        {"name": THROW, "type": {"kind": "int"}},
                        {"name": YREADY, "type": {"kind": "int"}},
                    ],
                    "methods": {},
                    "synthetic": True,
                    "aiter": True,
                    "elem": elem,
                },
            )
            self.declared.add(name)
        elif not tget(existing, "aiter"):
            self.fail(node, "PS2002", f"{name} clashes with an async iterator type")
        return _type({"kind": "class", "name": name, "elem": elem})

    def _agen_type(self, elem: dict[str, Any], send: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        """`AsyncGenerator[Y, S]` with a non-none send type: the synthetic type
        whose declared prefix adds the send slot at field 5.

        Every async generator frame whose send type is non-none carries SEND
        at exactly that index — the pinned five-field prefix is invariant and
        the send slot appends ahead of the frame's own locals — so a consumer
        typing the parameter as `AsyncGenerator[Y, S]` writes the sent value
        at a fixed offset through the ordinary field machinery. Acceptance
        (`_accepts_protocol`'s agen arm) proves the frame's send type is the
        annotation's, so the write the consumer compiles is the write the
        frame's yield reads."""
        name = f"coro.agen.{_type_slug(elem)}.{_type_slug(send)}"
        existing = self.classes.get(name)
        if existing is None:
            if name in self.declared:
                self.fail(node, "PS2002", f"{name} clashes with an async generator type")
            tset(
                self.classes,
                name,
                {
                    "fields": [
                        {"name": STATE, "type": {"kind": "int"}},
                        {"name": TASK, "type": dict(_RESUME_FUNC)},
                        {"name": RESULT, "type": elem},
                        {"name": THROW, "type": {"kind": "int"}},
                        {"name": YREADY, "type": {"kind": "int"}},
                        {"name": SEND, "type": send},
                    ],
                    "methods": {},
                    "synthetic": True,
                    "aiter": True,
                    "agen": True,
                    "elem": elem,
                    "send": send,
                },
            )
            self.declared.add(name)
        elif not tget(existing, "agen"):
            self.fail(node, "PS2002", f"{name} clashes with an async generator type")
        return _type({"kind": "class", "name": name, "elem": elem, "send": send})

    def _tuple_expr(
        self, node: ast.Tuple, span: dict[str, Any], expect: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        # A tuple literal in a variadic-tuple context - the annotation
        # `tuple[X, ...]` lowers as list[X] - is the homogeneous sequence
        # the context asked for: `(1, 2)` and `()` both lower as the list
        # display, exactly the representation the annotation itself carries
        # (issue #2007). The same path serves a plain list annotation,
        # where the tuple spelling means the same shape.
        if (
            expect is not None
            and tget(expect, "optional")
            and (tget(expect, "elem") is not None and not isinstance(tget(expect, "elem"), (str, int, bool, list)))
        ):
            inner = tacc(expect, "elem")
            if tget(inner, "kind") == "list":
                expect = inner
        if expect is not None and tget(expect, "kind") == "list":
            synth = ast.List(elts=list(node.elts))
            return self._list(synth, span, expect)
        if len(node.elts) < 1:
            self.fail(node, "PS2002", "tuples need at least one field")
        # Issue #417: an expected tuple type hands each field's type to its
        # element, so `return None, x` against `tuple[str | None, str | None]`
        # boxes each arm into the field's optional the way a bare
        # `return None` boxes into an `-> str | None` signature.
        fields = self._tuple_fields_of(expect)
        if fields is not None and len(fields) == len(node.elts):
            elems = [self._expr(elt, field) for elt, field in zip(node.elts, fields, strict=True)]
        else:
            elems = [self._expr(elt) for elt in node.elts]
        return self._materialize_tuple(elems, span, node)

    def _tuple_subscript(self, node: ast.Subscript, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        index = _const_int_index(node.slice)
        if index is None:
            self.fail(node, "PS2002", "a tuple index must be a constant")
        fields = tacc(self.classes[tacc(tacc(value, "type"), "name")], "fields")
        if index < 0:
            index += len(fields)
        if index < 0 or index >= len(fields):
            self.fail(node, "PS2002", "tuple index is out of range")
        field = fields[index]
        return _ir.attr(tacc(field, "name"), dict_to_type(tacc(field, "type")), dict_to_node(value), dict_to_span(span))

    def _optional_pipe(self, node: ast.BinOp) -> dict[str, Any] | None:
        arms = []
        pending = [node]
        while pending:
            cur = pending.pop()
            if isinstance(cur, ast.BinOp) and isinstance(cur.op, ast.BitOr):
                pending.append(cur.right)
                pending.append(cur.left)
            else:
                arms.append(cur)
        if not any(isinstance(arm, ast.Constant) and arm.value is None for arm in arms):
            return None
        rest = [arm for arm in arms if not (isinstance(arm, ast.Constant) and arm.value is None)]
        distinct = {ast.dump(arm) for arm in rest}
        if len(distinct) > 1:
            union = self._union_tagged_or_erased(rest, node)
            if tget(union, "union"):
                # `Cat | Dog | None` and supported scalar/mixed unions are
                # the tagged optional of the tagged union: one outer
                # empty/present cell whose payload is the union cell.
                return self._opt_type(union, node)
            self.fail(node, "PS1102", "an optional union with an unsupported arm is not in the IR")
        if not rest:
            return None
        return self._opt_type(self._annotation(rest[0]), node)

    def _opt_type(self, elem: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        kind = tacc(elem, "kind")
        if kind == "none":
            return _type({"kind": "none"})
        if kind == "dynval":
            # `object` and bare `Any` erase to the tagged dynamic sum, whose
            # arms already include None. Adding `| None` therefore names the
            # same type; wrapping it in opt_dynval would only hide the
            # narrowing dynval already has.
            return elem
        if tget(elem, "optional"):
            return elem
        name = "opt_" + _type_slug(elem)
        if _has_typevar(elem):
            # Issue #412: `T | None` in a generic signature is a template.
            # No class is declared for it (a TypeVar field has no layout);
            # `_subst` re-forms the concrete optional per instantiation.
            return _type(
                {"kind": "class", "name": name, "label": _show(elem) + " | None", "optional": True, "elem": elem}
            )
        existing = self.classes.get(name)
        if existing is None:
            if name in self.declared:
                self.fail(node, "PS2002", f"{name} clashes with an optional type")
            tset(
                self.classes,
                name,
                {
                    "fields": [
                        {"name": "_tag", "type": _type({"kind": "bool"})},
                        {"name": "_val", "type": elem},
                    ],
                    "methods": {},
                    "synthetic": True,
                    "optional": True,
                },
            )
            self.declared.add(name)
        elif not tget(existing, "optional"):
            self.fail(node, "PS2002", f"{name} clashes with an optional type")
        return _type({"kind": "class", "name": name, "label": _show(elem) + " | None", "optional": True, "elem": elem})


def _param(
    lowerer: Any, arg: ast.arg, fn: ast.FunctionDef | None = None, default: ast.expr | None = None
) -> dict[str, Any]:
    if arg.annotation is None:
        # Issue #500: an unannotated parameter with a default of a proven
        # type binds to that type. The default is a value the call site may
        # rely on, so its own lowered type is the fact, not a guess: this is
        # CPython's `def f(x=0)` reading as `x: int`. A default the peek
        # cannot type (None, an empty display, a call that does not lower)
        # keeps the fence. The compiler's own proof runs first so the
        # bridge and the pin only ever rescue what it refused.
        if default is not None:
            inferred = lowerer._infer_type_of(default)
            if inferred is not None and tacc(inferred, "kind") not in {"none", "func"}:
                return {"name": arg.arg, "type": inferred}
        # Checker bridge: the checker inferred the parameter's type (from
        # the default, the callers, or the body). Without a bridged answer
        # the fence stands (PS1001, param-inference family). Inside the
        # return peek the refusal becomes a caught fence, so the peek
        # returns None.
        if fn is not None:
            inferred = lowerer._bridge_param_type(fn, arg)
            if inferred is not None:
                return {"name": arg.arg, "type": inferred}
            # Cross-module pin (`pyscriptc infer`): the whole-package call
            # sites proved the parameter's type. Applied after the bridge
            # (the per-module map wins when both answer).
            inferred = lowerer._checker_pin_type(fn, arg)
            if inferred is not None:
                return {"name": arg.arg, "type": inferred}
        # Every proof refused: the fence stands. The return peek catches it
        # and returns None. An unannotated parameter is named by its own fence.
        lowerer.fail(arg, "PS1001", f"parameter {arg.arg} needs an annotation")
    return {"name": arg.arg, "type": lowerer._annotation(arg.annotation)}


def _ellipsis_const(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is Ellipsis


def _node_has_ellipsis(node: ast.AST) -> bool:
    return any(_ellipsis_const(child) for child in ast.walk(node))


def _io_parameter(node: ast.AST) -> str | None:
    """IO[bytes] and IO[str] are the handles open() already returns. Any other parameter stays fenced."""

    if isinstance(node, ast.Name) and node.id == "bytes":
        return "BytesIO"
    if isinstance(node, ast.Name) and node.id == "str":
        return "TextIO"
    return None


def _type_slug(typ: dict[str, Any]) -> str:
    raw = type_key(typ)
    return "".join(ch if ch.isalnum() else "_" for ch in raw).strip("_")


def _const_int_index(node: ast.expr, resolve: Any = None) -> int | None:
    """The int a constant index/member expression spells, or None.

    The extraction is the shared compile-time evaluator's (issue #1773):
    `t[2 - 3]` and `A = 1 << 4` in an enum body fold through the same
    algebra the IR positions use, so a computed constant answers in every
    position a literal did. Non-int answers and non-constant shapes still
    answer None, and the caller's fence stands for them. `resolve`, when
    the caller owns a scope - module constants, the members spelled so
    far - answers the names the algebra cannot.
    """

    value = evaluate_ast(node, resolve)
    if value is MISSING or isinstance(value, bool) or not isinstance(value, int):
        return None
    return value
