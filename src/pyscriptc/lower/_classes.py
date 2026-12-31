"""Class lowering and typing-annotation machinery.

`ClassesMixin` collects `class` statements (dataclasses, enums, synthetic
tuple/deque/OrderedDict shapes), lowers method signatures, and resolves
typing annotations. Moved verbatim from `lower.py` via `lower/__init__.py`;
no signature or behavior change.
"""

from __future__ import annotations

import ast
import copy
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc import coro
from pyscriptc.builtins import EXCEPTIONS, RESERVED_EXCEPTIONS
from pyscriptc.ctfe import MISSING, const_value, evaluate_ast, materialize
from pyscriptc.errors import span_of
from pyscriptc.ir import type_key, types_equal
from pyscriptc.lower._annotations import (
    AnnotationMixin,
    _type_slug,
)
from pyscriptc.lower._class_attrs import ClassAttrsMixin
from pyscriptc.lower._classes_more import ClassesMoreMixin
from pyscriptc.lower._core import (
    Fence,
    _assign,
    _binary_int,
    _compare,
    _concat_str,
    _const_bool,
    _const_int,
    _const_str,
    _const_truthy,
    _has_typevar,
    _mk_span,
    _mk_type,
    _name,
    _negated_type_checking_guard,
    _node_type,
    _node_type_kind,
    _plain_const_kind,
    _show,
    _sig_typevars,
    _type_checking_guard,
)
from pyscriptc.lower._expr import _builtin_call, _name_node
from pyscriptc.lower._expr_compare import _assign_node, _compare_node, _if_node, _unary_node
from pyscriptc.lower._ndarray import _dtype_of as _nd_dtype_of
from pyscriptc.lower._protocols import _exit_returns_bool
from pyscriptc.lower._stmt import _always_returns, _is_docstring
from pyscriptc.reflection import annotation_note, metaclass_note
from pyscriptc.reprspec import type_spec
from pyscriptc.restlower import method_spec as synth_method
from pyscriptc.restlower import path_attr, rest_call
from pyscriptc.restlower._dataclasses import (
    container_factory,
    factory_ast,
    marker_type,
)
from pyscriptc.restlower._popen import _reaped_fill
from pyscriptc.restlower._uuid import uuid_hex_attr
from pyscriptc.sigrec import T, type_to_dict
from pyscriptc.stdmore import (
    ALWAYS_CLASSES,
    CLASS_FIELDS,
    DEFERRED_CLASSES,
    PTR_CLASSES,
    RESERVED_CODE_EXCEPTIONS,
    SYNTHETIC_EXCEPTION_PARENTS,
    SYNTHETIC_EXCEPTIONS,
)
from pyscriptc.tacc import tacc, tget, thas, tmerge, tset
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _const_str_node(value: str, span: dict[str, Any]) -> dict[str, Any]:
    """The const str node one dict-IR const spells."""
    return _ir.const_node(_ir.P_STR, value, _ir.t_leaf("str"), _mk_span(span))


def _const_int_node(value: int, span: dict[str, Any]) -> dict[str, Any]:
    """The const int node one dict-IR const spells."""
    return _ir.const_node(_ir.P_INT, str(value), _ir.t_leaf("int"), _mk_span(span))


def _return_node(value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The return statement node."""
    return _ir.return_stmt(dict_to_node(value), _mk_span(span))


def _call_node(
    callee: dict[str, Any],
    args: list[dict[str, Any]],
    typ: dict[str, Any],
    span: dict[str, Any],
) -> dict[str, Any]:
    """The call node one dict-IR call spells."""
    return _ir.call(
        dict_to_node(callee),
        [dict_to_node(arg) for arg in args],
        _mk_type(typ),
        _mk_span(span),
        "",
        "",
        -1,
    )


def _class_call(name: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The call to a class constructor."""
    return _call_node({"kind": "class", "name": name}, args, typ, span)


_DUNDER_BINARY = {
    ast.Add: "__add__",
    ast.Sub: "__sub__",
    ast.Mult: "__mul__",
    ast.Div: "__truediv__",
    ast.FloorDiv: "__floordiv__",
    ast.Mod: "__mod__",
    ast.Pow: "__pow__",
    ast.BitOr: "__or__",
    ast.BitAnd: "__and__",
    ast.BitXor: "__xor__",
    ast.LShift: "__lshift__",
    ast.RShift: "__rshift__",
}

_DUNDER_REFLECTED = {
    ast.Add: "__radd__",
    ast.Sub: "__rsub__",
    ast.Mult: "__rmul__",
    ast.Div: "__rtruediv__",
    ast.FloorDiv: "__rfloordiv__",
    ast.Mod: "__rmod__",
    ast.Pow: "__rpow__",
    ast.BitOr: "__ror__",
    ast.BitAnd: "__rand__",
    ast.BitXor: "__rxor__",
    ast.LShift: "__rlshift__",
    ast.RShift: "__rrshift__",
}


def _function_call(fname: str, args: list[dict[str, Any]], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The call to a lowered function."""
    return _call_node({"kind": "function", "name": fname}, args, typ, span)


def _const_keyword_value(node: ast.expr) -> bool:
    """Whether a class keyword value is a plain constant (issue #1709): a
    literal, or a signed numeric literal."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return isinstance(node.operand, ast.Constant) and isinstance(node.operand.value, (int, float))
    return False


def _attr_node(value: dict[str, Any], name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The attribute read node."""
    return _ir.attr(name, _mk_type(typ), dict_to_node(value), _mk_span(span))


def _setattr_node(obj: dict[str, Any], name: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The attribute write node."""
    return _ir.setattr_stmt(dict_to_node(obj), name, dict_to_node(value), _mk_span(span))


def _binary_node(
    op: str, left: dict[str, Any], right: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    """The binary operation node."""
    return _ir.binary(op, dict_to_node(left), dict_to_node(right), _mk_type(typ), _mk_span(span))


def _expr_stmt_node(expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """The expression statement node."""
    return _ir.expr_stmt(dict_to_node(expr), _mk_span(span))


def _setter_method_name(prop: str) -> str:
    """The emitted name of a property's setter (D4a, issue #439).

    The getter keeps the property name; the setter takes the mangled
    `name.__set__` spelling so the two bodies never collide in the
    emitted class record.
    """
    return f"{prop}.__set__"


def _type_rt(typ: dict[str, Any]) -> dict[str, Any]:
    """The exact type dict one dict-IR type spells, through the T record."""
    return dict_to_type(typ)


def _leaf_type(kind: str) -> dict[str, Any]:
    """The leaf type record one dict-IR leaf type spells."""
    return _type_rt(_ir.t_leaf(kind))


def _list_type(elem: dict[str, Any]) -> dict[str, Any]:
    """The list type record one dict-IR list type spells."""
    return _type_rt(_ir.t_list(dict_to_type(elem)))


def _class_type(name: str) -> dict[str, Any]:
    """The class type record one dict-IR class type spells."""
    return _type_rt(_ir.t_class(name))


def _param_row(name: str, typ: dict[str, Any]) -> dict[str, Any]:
    """The `{name, type}` parameter row one lowered parameter spells."""
    row: dict[str, Any] = {}
    tset(row, "name", name)
    tset(row, "type", _type_rt(typ))
    return row


def _self_param(class_name: str) -> dict[str, Any]:
    """The `self` parameter row typed at its class."""
    return _param_row("self", _class_type(class_name))


def _type_kind(typ: dict[str, Any]) -> str:
    """The kind tag of a type record, read off the typed `T` record."""
    if isinstance(typ, dict) and "kind" in typ:
        return typ["kind"]
    return _mk_type(typ).kind


def _maybe_type_kind(typ: dict[str, Any]) -> str | None:
    """The kind tag of a type record that may carry none."""
    if not thas(typ, "kind"):
        return None
    return _type_kind(typ)


def _node_kind(node: dict[str, Any]) -> str:
    """The kind tag of an IR node record, read off the typed node record."""
    return dict_to_node(node).kind


def _maybe_node_kind(node: dict[str, Any] | None) -> str | None:
    """The kind tag of an IR node record that may carry none."""
    if node is None or not thas(node, "kind"):
        return None
    return _node_kind(node)


def _record_kind(record: dict[str, Any]) -> str:
    """The kind tag of a record the typed layer cannot carry.

    A class-base descriptor (`enum`, `exception`, `class`) is not an IR
    node and has no typed record, so its tag stays a plain dict read, in
    one place.
    """
    kind: str = tacc(record, "kind")
    return kind


def _substitute_name(node: ast.stmt, name: str, replacement: ast.expr) -> ast.stmt:
    """One body copy of a compile-time-unrolled loop with the loop variable's
    reads replaced by the iteration's constant (issue #1774).

    The binding statements themselves are exempt — a Store context is the
    loop variable being written, not read, and the body copy that rebinds
    the variable keeps its own target. Bodies carrying a nested definition
    never reach here (the scan fences them): a def could shadow or capture
    the name, where substitution would silently change the meaning.
    """

    class _Substitute(ast.NodeTransformer):
        def visit_Name(self, inner: ast.Name) -> ast.AST:
            if inner.id == name and isinstance(inner.ctx, ast.Load):
                return copy.deepcopy(replacement)
            return inner

    return _Substitute().visit(node)


#: The default markers the class body pass produces. A marker is not an
#: IR node: the construction site that omits the argument replays it, so
#: its kind tag stays a plain dict read (issue #444).
DEFAULT_MARKERS = frozenset({"tuple-default", "factory-default", "field-const-default"})


def _default_kind(default: dict[str, Any]) -> str:
    """The kind tag of a default value: an IR node or a default marker."""
    kind = tget(default, "kind")
    if kind in DEFAULT_MARKERS:
        return str(kind)
    return _node_kind(default)


def _base_kind(base: dict[str, Any]) -> str:
    """The kind tag of a class-base descriptor."""
    return _record_kind(base)


_BASE_ENUM = "enum"
_BASE_EXCEPTION = "exception"


def _enum_base(name: str) -> dict[str, str]:
    """The enum base descriptor one `_resolve_base` spells."""
    return {"kind": _BASE_ENUM, "name": name}


def _exception_base(name: str) -> dict[str, str]:
    """The exception base descriptor one `_resolve_base` spells."""
    return {"kind": _BASE_EXCEPTION, "name": name}


def _tuple_default(elems: list[dict[str, Any]], typ: dict[str, Any]) -> dict[str, Any]:
    """The tuple-default marker record a fixed-shape default spells.

    The marker is not an IR node: the call site replays the stored constant
    elements, so the record stays a plain dict.
    """
    row: dict[str, Any] = {}
    tset(row, "kind", "tuple-default")
    tset(row, "elems", elems)
    tset(row, "type", typ)
    return row


def _bare_leaf(kind: str) -> dict[str, Any]:
    """The bare leaf type record an isinstance target spells.

    The `bare` bit has no typed `T` slot, so the record stays a plain dict.
    """
    row: dict[str, Any] = {}
    tset(row, "kind", kind)
    tset(row, "bare", True)
    return row


def _field_rows(fields: list[tuple[str, T]]) -> list[dict[str, Any]]:
    """The `{name, type}` dict rows of `(name, T)` records, the
    record-to-dict boundary of `CLASS_FIELDS` (the typing-hygiene slice).
    """

    return [{"name": name, "type": type_to_dict(typ)} for name, typ in fields]


# Spellings of the bottom type: a function annotated with one never returns a
# value to its caller (issue #645). Accepted bare or as `typing.` /
# `typing_extensions.` attributes.
# Tier-2 erasure (the tiered-lowering decision; see
# `.agents/docs/design/checker-bridge.md`):
# static-typing constructs that vanish before emission. `abc` is an erased
# module, so these names arrive through `type_aliases` or an erased
# `_resolve_module` triple.
_ERASED_BASES = frozenset({"ABC", "ABCMeta", "Protocol"})
_ERASED_DECORATORS = frozenset({"abstractmethod", "overload"})
# The dynamic attribute protocol is refused by design (issue #432, the
# PS42xx refusal family). A hook that intercepts attribute access or writes
# has nothing to run in: attribute access resolves statically to declared
# fields, so the hook would be silently dropped (`__del__`) or silently
# bypassed (`__setattr__` wrote straight to the field). The refusal names
# the hook instead of letting the divergence through.
#
# `@property` getters are not in this table: they lower, and the getter is
# called at the read site.
#
# D2 (issue #434): `__getattr__` is out of this table for one shape only, a
# plain `def __getattr__(self, name: str) -> T` method: unknown-name READ
# sites then lower as a direct hook call with the name as a compile-time
# constant (`_getattr_hook_call`). Every other hook here still fences at its
# definition, and a hook whose signature fences never becomes dispatchable
# (the refusal stays a refusal).
#
# D3 (issue #436): `__setattr__` is out of this table for one shape only, a
# plain `def __setattr__(self, name: str, value: T) -> None` method: unknown-
# name WRITE sites then lower as a direct hook call with the name as a
# compile-time string constant and the value boxed into a tagged dynamic
# value (`_setattr_hook_call`), CPython's object.__setattr__ spelling the
# hook body uses to store. A `@dataclass` class keeps refusing the hook
# (PS2002): the generated `__init__` writes straight to the fields, where
# CPython routes every write through the hook, so the two would silently
# diverge.
_REFUSED_HOOKS: dict[str, str] = {
    "__getattribute__": "PS4201",
    "__delattr__": "PS4202",
    "__del__": "PS4203",
}


_CONST_FIELD_TYPES: dict[type, dict[str, Any]] = {
    bool: {"kind": "bool"},
    int: {"kind": "int"},
    float: {"kind": "float"},
    str: {"kind": "str"},
    bytes: {"kind": "bytes"},
}

_CONTAINER_CTOR_NAMES = frozenset({"list", "dict", "set"})


def _empty_container_value(node: ast.expr) -> bool:
    """An empty container display or its nullary constructor spelling."""
    if isinstance(node, (ast.List, ast.Set)):
        return not node.elts
    if isinstance(node, ast.Dict):
        return not node.keys
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _CONTAINER_CTOR_NAMES
        and not node.args
        and not node.keywords
    )


def _container_value_kind(node: ast.expr) -> str | None:
    if isinstance(node, ast.List):
        return "list"
    if isinstance(node, ast.Dict):
        return "dict"
    if isinstance(node, ast.Set):
        return "set"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _CONTAINER_CTOR_NAMES:
        return node.func.id
    return None


_SCALAR_WRITE_KINDS = frozenset({"bool", "int", "float", "str", "bytes"})


class ClassesMixin(ClassAttrsMixin, ClassesMoreMixin, AnnotationMixin):
    def _install_class_export(
        self,
        local: str,
        item: dict[str, Any],
        stmt: ast.AST,
        fences: list[Fence],
        module: str | None = None,
    ) -> None:
        name = str(tacc(item, "name"))
        if name in self.classes and not tget(self.classes[name], "imported"):
            fences.append(Fence("PS2002", f"{local} is already bound", span_of(stmt, self.filename), None))
            return
        if tget(item, "island") or not thas(item, "info"):
            # An island class row carries no shape (the defining module plans
            # the body for its own island floor), so there is nothing to
            # install here; the call site fences it on its own.
            return
        info = copy.deepcopy(tacc(item, "info"))
        tset(info, "imported", True)
        # The export table carries the MRO list and the primary-base spine
        # (issue #732): a consumer that subclasses this class resolves an
        # inherited method's owner through them. The table stores the spine
        # as a list (the export rows are plain data), so it becomes a set
        # here, the shape the class records carry.
        if thas(info, "chain") and isinstance(tacc(info, "chain"), list):
            tset(info, "chain", set(tacc(info, "chain")))
        tset(self.classes, name, info)
        tset(self.class_aliases, local, name)
        self.known_classes.add(local)
        self.known_classes.add(name)
        self.declared.add(local)
        self.declared.add(name)
        if module is not None:
            self._install_frame_exports(module, info, stmt, fences)
        # The reachable surface: a method signature that names a class the
        # consumer never imports (`ini["s"]` returns a SectionWrapper the
        # program never spells) still needs that class's shape, or the
        # dunder dispatch on the result fences. The install recurses: the
        # method's own signatures may name further classes.
        for method_sig in tget(info, "methods", {}).values():
            self._install_signature_classes(module, method_sig[0], stmt, fences)
            self._install_signature_classes(module, [method_sig[1]], stmt, fences)
        # The same reachability for field types (issue #1926): the consumer's
        # whole contract on a nested shape is reading `screen.cursor.x`, so
        # the field rows prime their class shapes exactly the way the method
        # signatures do. The recursion is cycle-safe: the class is in
        # self.classes before the walk, so a pair of mutually typed fields
        # terminates.
        field_types: list[dict[str, Any]] = []
        for row in tget(info, "fields", []):
            if isinstance(row, dict) and (
                tget(row, "type") is not None and not isinstance(tget(row, "type"), (str, int, bool, list))
            ):
                field_types.append(tacc(row, "type"))
        self._install_signature_classes(module, field_types, stmt, fences)

    def _install_signature_classes(
        self, module: str | None, types: list[dict[str, Any]], stmt: ast.AST, fences: list[Fence]
    ) -> None:
        """Install the class exports a lowered signature names (issue #415).

        A method that takes or returns a class (`__getitem__` answers a
        `SectionWrapper`) needs that class's shape on the consumer side, the
        way `_install_return_class` brings a generator's frame class over:
        the defining module still emits it, the consumer sees it imported.
        Recursion walks the newly installed class's own signatures, so a
        chain (`ini["s"]` -> SectionWrapper -> `sw["k"]` -> str) pulls in
        everything the reachable surface dispatches on.
        """
        worklist: list[dict[str, Any]] = list(types)
        while worklist:
            typ = worklist.pop()
            if not isinstance(typ, dict) and not hasattr(typ, "kind"):
                continue
            if _maybe_type_kind(typ) != "class":
                # A container element type can carry the class the consumer
                # needs (`rows: List[SiteRow]`, issue #1897): the read of
                # `cat.rows[0].name` dispatches on SiteRow exactly the way a
                # direct field type does, so the walk reaches into the
                # container spellings - list/set elem, dict key and value,
                # the optional's elem.
                for nested_key in ("elem", "key", "value"):
                    nested = tget(typ, nested_key)
                    if isinstance(nested, dict) or (nested is not None and hasattr(nested, "kind")):
                        worklist.append(nested)
                continue
            name = str(tacc(typ, "name"))
            if name in self.classes:
                continue
            if module is None:
                continue
            item = self._export_lookup(module, name)
            if item is None or _record_kind(item) != "class":
                continue
            self._install_class_export(name, item, stmt, fences, module)

    def _install_frame_exports(self, module: str, info: dict[str, Any], stmt: ast.AST, fences: list[Fence]) -> None:
        """Install the frame classes a resumable method's outward type names.

        A generator method returns its frame class (`gen.C.m`), so a
        consumer that calls the method but never names the frame still has
        to type the loop local and dispatch `__iter__`/`__next__` on it. The
        frame class rides the export table next to the owner class (the
        defining module emits it), and the consumer installs it here, the
        way `_install_return_class` does for a generator function's frame
        (issue #441).
        """
        methods = tget(info, "methods")
        if not isinstance(methods, dict):
            return
        for _mname, sig in methods.items():
            if not isinstance(sig, (list, tuple)) or len(sig) != 2:
                continue
            ret = sig[1]
            if ret is None or isinstance(ret, (str, int, bool, list)) or tget(ret, "kind") != "class":
                continue
            frame = str(tget(ret, "name", ""))
            if not frame.startswith(("gen.", "cm.")) or frame in self.classes:
                continue
            item = self._export_lookup(module, frame)
            if item is None or tget(item, "kind") != "class" or tget(item, "island"):
                continue
            self._install_class_export(frame, item, stmt, fences, module)

    def _install_synthetics(self, class_nodes: list[ast.ClassDef], fences: list[Fence]) -> None:
        self.synthetics.update(ALWAYS_CLASSES)
        specs: dict[str, list[dict[str, Any]]] = {}
        if thas(self.synthetics, "Pattern"):
            tset(
                specs,
                "Pattern",
                [
                    {"name": "pattern", "type": _leaf_type("str")},
                    {"name": "flags", "type": _leaf_type("int")},
                ],
            )
        if thas(self.synthetics, "Match"):
            # %cls.Match layout mirrors the runtime PsMatch: the subject
            # text plus a flat i64 span list, -1 for groups that did not take part.
            tset(
                specs,
                "Match",
                [
                    {"name": "_text", "type": _leaf_type("str")},
                    {"name": "_spans", "type": _list_type(_leaf_type("int"))},
                ],
            )
        if thas(self.synthetics, "SplitResult"):
            tset(
                specs,
                "SplitResult",
                [
                    {"name": name, "type": _leaf_type("str")}
                    for name in ("scheme", "netloc", "path", "query", "fragment")
                ],
            )
        if thas(self.synthetics, "ParseResult"):
            tset(
                specs,
                "ParseResult",
                [
                    {"name": name, "type": _leaf_type("str")}
                    for name in ("scheme", "netloc", "path", "params", "query", "fragment")
                ],
            )
        if thas(self.synthetics, "HTTPError"):
            tset(specs, "HTTPError", _field_rows(tacc(CLASS_FIELDS, "HTTPError")))
        if thas(self.synthetics, "URLError"):
            tset(specs, "URLError", _field_rows(tacc(CLASS_FIELDS, "URLError")))
        for name in sorted(self.synthetics):
            if name in CLASS_FIELDS:
                tset(specs, name, _field_rows(CLASS_FIELDS[name]))
        user_names = {node.name for node in class_nodes}
        for name, fields in specs.items():
            existing = self.classes.get(name)
            if existing is not None and tget(existing, "synthetic"):
                # The argparse handlers can declare their classes while the
                # entry is split, before this pass runs; the same class twice
                # is a re-install, not a clash.
                continue
            if name in user_names or name in self.declared:
                clash = next((node for node in class_nodes if node.name == name), None)
                fences.append(
                    Fence(
                        "PS2002",
                        f"{name} clashes with a lowered stdlib type",
                        span_of(clash if clash is not None else ast.Pass(), self.filename),
                        None,
                    )
                )
                continue
            self.declared.add(name)
            record = {
                "fields": fields,
                "own_fields": list(fields),
                "methods": {},
                "method_kind": {},
                "method_owner": {},
                "synthetic": True,
                "deferred": name in DEFERRED_CLASSES,
                "base": None,
            }
            if name in SYNTHETIC_EXCEPTIONS:
                # The runtime registers the class so `except HTTPError`
                # matches through the OSError chain like CPython's.
                tset(record, "exception", True)
                tset(record, "exc_code", self.exc_n)
                self.exc_n += 1
                tset(record, "exc_parent", SYNTHETIC_EXCEPTIONS[name])
            elif name in SYNTHETIC_EXCEPTION_PARENTS:
                # The same registration with an explicit parent: CPython's
                # subprocess.TimeoutExpired derives from SubprocessError (a
                # plain Exception), so `except TimeoutError` must not match
                # it (issue #1223).
                tset(record, "exception", True)
                tset(record, "exc_code", self.exc_n)
                self.exc_n += 1
                tset(record, "exc_parent", SYNTHETIC_EXCEPTION_PARENTS[name])
            elif name in RESERVED_CODE_EXCEPTIONS:
                # A reserved-code exception (queue.Empty): the code is fixed
                # at the top of the i32 space, so user codes never shift and
                # the runtime needs no registration.
                tset(record, "exception", True)
                tset(record, "exc_code", RESERVED_CODE_EXCEPTIONS[name])
                tset(record, "exc_parent", 7)
            tset(self.classes, name, record)

    def _lower_initsub_hooks(self, class_nodes: list[ast.ClassDef], fences: list[Fence]) -> None:
        """Emit the `__init_subclass__` call of every class statement (issue #1709).

        CPython fires the nearest base chain's hook once per subclass at class
        creation, with `cls` bound to the subclass under creation. pyscriptc
        classes are compile-time, so the calls join the module's global
        initializers in class-definition order, after every other module init:
        the registration shape (`registry` initialized at module scope, the
        hook appending into it) reads the initialized globals.

        The hook is looked up in the class's parent chain only: a class's own
        `__init_subclass__` fires for its subclasses, never for itself. The
        `cls` argument is the subclass's compile-time class id - the same
        value a classmethod receiver carries (issue #447). Class keywords
        forward; they must be constants, and a class statement with keywords
        but no hook in the chain keeps the PS1203 fence CPython would raise
        as a TypeError at creation time.
        """
        for node in class_nodes:
            info = self.classes.get(node.name)
            if info is None:
                continue
            span = span_of(node, self.filename)
            owner = None
            sig = None
            for ancestor in tget(info, "mro", [node.name])[1:]:
                ainfo = self.classes.get(ancestor)
                if ainfo is None:
                    continue
                owns_hook = tget(tget(ainfo, "method_owner", {}), "__init_subclass__") == ancestor
                if owns_hook and thas(tget(ainfo, "methods", {}), "__init_subclass__"):
                    owner = ancestor
                    sig = tacc(tacc(ainfo, "methods"), "__init_subclass__")
                    break
            kws = list(self.initsub_class_keywords.get(node.name, []))
            if owner is None or sig is None:
                if kws:
                    fences.append(Fence("PS1203", "class keywords are not lowered", span, None))
                continue
            bad = next((kw for kw in kws if not _const_keyword_value(kw.value)), None)
            if bad is not None:
                fences.append(Fence("PS2002", "a class keyword argument must be a constant", span, None))
                continue
            saved_locals = dict(self.locals)
            saved_prelude = self.prelude
            saved_function = self.function
            self.locals = {}
            self.prelude = []
            self.function = "__module__"
            try:
                fake = ast.Call(
                    func=ast.Attribute(
                        value=ast.Name(id=node.name, ctx=ast.Load()), attr="__init_subclass__", ctx=ast.Load()
                    ),
                    args=[],
                    keywords=kws,
                )
                try:
                    args = self._fill_args(fake, sig[0], f"the {node.name} class creation")
                except Fence as exc:
                    fences.append(exc)
                    continue
                if self.prelude:
                    # Constant keyword values never need a prelude; a fill that
                    # produced one is outside the constant shape this pass lowers.
                    fences.append(Fence("PS2002", "a class keyword argument must be a constant", span, None))
                    continue
            finally:
                self.locals = saved_locals
                self.prelude = saved_prelude
                self.function = saved_function
            cls_id = _const_int(self._class_ids.of(node.name), span)
            call = _function_call(f"cls.{owner}.__init_subclass__", [cls_id, *args], sig[1], span)
            self.initsub_inits.append(call)

    def _is_field_call(self, node: ast.expr) -> bool:
        """Whether the expression is the `dataclasses.field` call, spelled
        either `field(...)` or `dataclasses.field(...)`."""

        if not isinstance(node, ast.Call):
            return False
        if isinstance(node.func, ast.Name):
            binding = self.bindings.get(node.func.id)
            return binding is not None and binding.module == "dataclasses" and binding.attr == "field"
        if isinstance(node.func, ast.Attribute):
            resolved = self._resolve_module(node.func)
            return resolved is not None and resolved[1] == "dataclasses" and resolved[2] == "field"
        return False

    def _fold_field_default(self, node: ast.expr, typ: dict[str, Any]) -> dict[str, Any] | None:
        """The compile-time value of a dataclass default, materialized.

        The pre-lowering evaluator's position (issue #1774): `x: int =
        BASE + 5` is a constant the algebra already proves, so the field
        takes the folded const exactly as if the user had written the
        literal. Anything the algebra refuses — a call, a shape with no
        literal spelling — answers None here and the ordinary lowering
        path keeps its own rules for it.

        The fold is only the scalar concrete spellings. The ordinary path
        lowers the default under the field type as context, and a raw
        materialized const is exactly that lowering only for the scalars:
        an `object` field boxes its default as a dynamic value, a
        container's element types drive per-element shapes, and the fold
        would answer the unboxed literal — the regression of
        `v: object = 5`, whose constructor then rejected its own default.
        """
        if tget(typ, "kind") not in ("int", "str", "float", "bool", "bytes"):
            return None
        value = evaluate_ast(node, self._resolve_module_constant)
        if value is MISSING:
            return None
        out = materialize(value, span_of(node, self.filename))
        if out is MISSING:
            return None
        return out

    def _resolve_module_constant(self, node: ast.expr) -> Any:
        """The constant value of a bare module-scope name, or MISSING.

        The resolver scope evaluate_ast owns nothing about: module
        constants live in the scan's table as lowered const nodes, so the
        answer is the const payload. Annotated slots, imported names and
        anything not yet a constant stay MISSING, and the expression
        keeps its ordinary lowering.
        """
        if not isinstance(node, ast.Name):
            return MISSING
        stored = self.constants.get(node.id)
        if stored is None:
            return MISSING
        return const_value(stored)

    def _field_default(self, node: ast.Call, typ: dict[str, Any]) -> dict[str, Any]:
        """Lower one `field(default_factory=...)` into the factory marker.

        The call rides the rest handler (`rest_call`); the expectation is
        the annotation's field type, so a callable factory's return type
        is checked against the annotation here.
        """
        return rest_call(self, node, span_of(node, self.filename), "dataclasses", "field", typ)

    def _is_tuple_annotation(self, typ: dict[str, Any]) -> bool:
        """Whether the annotation names a fixed-shape tuple class."""
        return _maybe_type_kind(typ) == "class" and bool(tget(self.classes.get(tacc(typ, "name"), {}), "tuple"))

    def _tuple_field_default(self, node: ast.expr, typ: dict[str, Any], stmt: ast.AnnAssign) -> dict[str, Any]:
        """Lower a fixed-shape tuple default into the tuple-default marker.

        The marker stores the constant elements, not a materialized
        record: the construction site that omits the argument replays the
        elements into a fresh record, the same rule the function default
        follows.
        """
        field_rows = tacc(self.classes[tacc(typ, "name")], "fields")
        if not isinstance(node, ast.Tuple) or len(node.elts) != len(field_rows):
            self.fail(stmt, "PS2002", "a tuple default must match the annotation's shape")
        elems = []
        for elt, frow in zip(node.elts, field_rows, strict=True):
            ev = self._expr(elt, tacc(frow, "type"))
            self._expect(elt, tacc(ev, "type"), tacc(frow, "type"), stmt.target.id)
            if _node_kind(ev) != "const":
                self.fail(elt, "PS2002", "a tuple default element must be a constant")
            elems.append(ev)
        return _tuple_default(elems, typ)

    def _field_const_default(self, marker: dict[str, Any], typ: dict[str, Any], stmt: ast.AnnAssign) -> dict[str, Any]:
        """Lower one `field(default=<constant>)` into a plain default.

        The marker holds the default's AST node (the rest handler cannot
        lower it: the class-body collect pass runs before the module's
        function signatures are known). The value lowers here, against the
        annotation, the same rule the bare `x: T = <constant>` spelling
        follows: a constant, an `Optional` that takes `None`, or a
        fixed-shape tuple whose elements are constants.
        """
        node = tget(marker, "default_ast")
        if node is None:
            # `field(init=False)` with no default (issue #452): CPython
            # leaves the field unset, so the read raises `AttributeError`.
            # The lowered struct always has the slot, so this shape has no
            # right answer and fences here.
            self.fail(stmt, "PS2002", "field(init=False) needs a default")
        assert isinstance(node, ast.expr)
        if self._is_tuple_annotation(typ):
            return self._tuple_field_default(node, typ, stmt)
        value = self._expr(node, None if tget(typ, "optional") else typ)
        if _node_kind(value) != "const":
            self.fail(node, "PS2002", "a field default must be a constant")
        return value

    def _check_factory_default(self, stmt: ast.AnnAssign, marker: dict[str, Any], typ: dict[str, Any]) -> None:
        """Type-check one factory default against the annotation.

        The container factories build the empty container of the field's
        type, so a container annotation is the only shape that lowers; a
        callable factory's result type is the annotation itself, which the
        rest handler already checked.
        """
        name = container_factory(marker)
        if name is None:
            return
        if name == "list" and _type_kind(typ) == "list" and not tget(typ, "set") and tget(typ, "elem") is not None:
            return
        if name == "set" and _type_kind(typ) == "list" and tget(typ, "set") and tget(typ, "elem") is not None:
            return
        if name == "dict" and _type_kind(typ) == "dict":
            return
        if _type_kind(typ) == "func":
            return
        self.fail(stmt, "PS1003", f"default_factory={name} needs a matching container annotation")

    def _collect_class(self, node: ast.ClassDef) -> None:
        abc_meta = any(self._is_abcmeta_keyword(kw) for kw in node.keywords)
        keywords = [kw for kw in node.keywords if not self._is_abcmeta_keyword(kw)]
        if keywords:
            if any(kw.arg == "metaclass" for kw in keywords):
                self.fail(node, "PS1203", metaclass_note())
            # Class keywords forward to the nearest `__init_subclass__` in
            # the base chain (issue #1709). Whether the chain carries one is
            # unknown until the method tables close, so the keywords record
            # here and the emission pass validates: no hook in the chain
            # keeps the PS1203 fence there.
            self.initsub_class_keywords[node.name] = keywords
        if node.name in self.bindings or node.name in self.sigs or node.name in self.declared:
            self.fail(node, "PS2002", f"{node.name} is already bound")
        deco = self._class_decorator(node)
        # class C(object) and class C(object,) are the same class as class C.
        # object.__init__ is not emitted. `ABC`/`ABCMeta`/`Protocol` bases
        # erase the same way: the class lowers as a plain class.
        bases: list[dict[str, str]] = []
        type_params: list[str] = []
        protocol = False
        abc_base = abc_meta
        # The enum-as-int mixin spelling (issue #1314): `class C(int, Enum)`
        # is CPython's documented IntEnum spelling, so the bare `int` base
        # erases here and the enum base drives the enum collection. The
        # erase happens only in that spelling: an `int` base on its own
        # keeps the `this class base is not lowered` fence.
        int_bases = {id(b) for b in node.bases if isinstance(b, ast.Name) and b.id == "int"}
        str_bases = {id(b) for b in node.bases if isinstance(b, ast.Name) and b.id == "str"}
        enum_mixin = False
        str_mixin = False
        mixin_bases = int_bases | str_bases
        if mixin_bases:
            others = [b for b in node.bases if id(b) not in mixin_bases]
            if any(self._enum_base_name(other) is not None for other in others):
                # `class C(int, Enum)` is CPython's documented IntEnum
                # spelling and `class C(str, Enum)` the StrEnum one: the
                # scalar base erases and the enum base drives the enum
                # collection. The erase happens only in the mixin spelling:
                # a scalar base on its own keeps the `this class base is
                # not lowered` fence.
                enum_mixin = bool(int_bases)
                str_mixin = not enum_mixin and bool(str_bases)
                node.bases = others
        for base_node in node.bases:
            if self._is_builtin_object(base_node):
                continue
            if self._namedtuple_base_name(base_node) is not None:
                # `class C(NamedTuple)`: the body declares the fields, and
                # the class lowers as a tuple record.
                if len(node.bases) > 1:
                    self.fail(node, "PS2002", "a NamedTuple class has no other base")
                self._collect_namedtuple_class(node)
                return
            generic_params = self._generic_base(base_node)
            if generic_params is not None:
                # `class C(Generic[T])` erases: the parameter list records
                # nothing at runtime; the declared TypeVars parameterize
                # the class's annotations for call-site instantiation.
                type_params = generic_params
                continue
            erased = self._erased_base_name(base_node)
            if erased is not None:
                protocol = protocol or erased == "Protocol"
                abc_base = True
                continue
            resolved = self._resolve_base(base_node)
            if _base_kind(resolved) != "class" and len(node.bases) > 1:
                self.fail_base(
                    node,
                    "PS2002",
                    "multiple inheritance needs lowered class bases",
                    base_node,
                )
            bases.append(resolved)
        base = bases[0] if bases else None
        # The int-mixin enum spelling (issue #1314): `class C(int, Enum)` is
        # CPython's IntEnum spelling, so the collected enum's base is the
        # integer one and the members answer as ints.
        if base is not None and _base_kind(base) == "enum" and enum_mixin:
            base = _enum_base("IntEnum")
        if base is not None and _base_kind(base) == "enum" and str_mixin:
            base = _enum_base("StrEnum")
        if deco == "dataclass" and base is not None:
            # The dataclass base (issue #452): CPython lets a dataclass
            # extend a dataclass, and the child's fields follow the base's.
            # Only a dataclass base lowers: a plain class base would mix
            # the two constructor shapes, and the base's own `__init__` is
            # not the dataclass one.
            base_info = self.classes.get(str(tacc(base, "name")))
            if base_info is None or tget(base_info, "generated_init") != "dataclass":
                self.fail(node, "PS2002", "a dataclass base is not lowered")
        if base is not None and _base_kind(base) == "enum":
            parent = str(tget(base, "parent", ""))
            if parent:
                self.enum_parent_of[node.name] = parent
                self.enum_base_members[node.name] = dict(tget(self.classes.get(parent, {}), "members", {}))
            self._collect_enum(node, str(tacc(base, "name")))
            return
        self.declared.add(node.name)
        parent_name = tacc(base, "name") if base is not None else None
        parent = self.classes.get(parent_name) if parent_name and base and _base_kind(base) == "class" else None
        inherited = list(tacc(parent, "fields")) if parent is not None else []
        inherited_types = {tacc(field, "name"): tacc(field, "type") for field in inherited}
        # Extra bases contribute the fields the earlier bases do not already
        # name: the primary base's layout stays a literal prefix, which is what
        # shared parent methods GEP against.
        for extra in bases[1:]:
            for field in tacc(self.classes[tacc(extra, "name")], "fields"):
                prior = inherited_types.get(tacc(field, "name"))
                if prior is not None:
                    if not types_equal(prior, tacc(field, "type")):
                        self.fail(node, "PS2002", f"base field {tacc(field, 'name')} has conflicting types")
                    continue
                inherited.append(field)
                inherited_types[tacc(field, "name")] = tacc(field, "type")
        mro, chain = self._mro_chain(node, bases)
        fields: list[dict[str, Any]] = []
        methods: list[tuple[ast.FunctionDef, str]] = []
        seen: set[str] = set()
        seen_default = False
        # Class-level constants: `name = <fold>` and `name: T = <fold>` keep
        # a compile-time value readable as `C.name` and `obj.name`, never an
        # instance field. Ancestor constants merge in MRO order so the
        # nearest definer wins, the same rule instance attribute lookup
        # follows.
        class_constants: dict[str, dict[str, Any]] = {}
        for ancestor in reversed(mro[1:]):
            ancestor_constants = tget(self.classes.get(ancestor, {}), "constants")
            if ancestor_constants:
                class_constants.update(ancestor_constants)
        # The annotated types of the class body's constant attributes
        # (`x: T = <const>`). The constant is a class attribute in
        # CPython, and the annotation still names the type of the value
        # an instance may carry: a written `__init__` that assigns
        # `self.x` proves an instance field of that type, and the
        # instance field shadows the class attribute (issue #444).
        const_types: dict[str, dict[str, Any]] = {}
        for ancestor in reversed(mro[1:]):
            ancestor_types = tget(self.classes.get(ancestor, {}), "const_types")
            if ancestor_types:
                const_types.update(ancestor_types)
        # Class-body assignments with a runtime value (`x = f()`, a
        # comprehension, a container of computed elements): the value lowers
        # after the signature pass into the class's initializer, and the
        # attribute reads through a runtime slot keyed `C.x`. The statements
        # are recorded here; `_lower_class_attrs` lowers them.
        runtime_attrs: list[tuple[str, ast.stmt]] = []
        # Declaration-only Protocol/ABC methods carry no emitted body, but
        # their signatures are still the dispatch contract a concrete
        # implementation must meet. The AST rows stay out of the emitted
        # method list; the signature pass below records them separately.
        declaration_methods: list[ast.FunctionDef] = []
        abstract_methods: set[str] = set()
        # The cached properties of this class (issue #440): each one owns a
        # hidden value slot and a hidden computed flag in the class's struct
        # layout, so the value survives the first read per instance.
        cached_props: list[str] = []
        cached_names: set[str] = set()
        # The class namespace shadows the module scope inside the body
        # (issue #1824): the fold resolves the body's own constants first,
        # and a name the body bound as a runtime attribute refuses the fold
        # outright instead of falling through to a same-named module
        # constant — the value then lowers against the runtime slot, where
        # the read sequencing is honest. Both tables mutate as the scan
        # walks the body, so the fold observes the bindings in source order
        # exactly like the class namespace does.
        runtime_bound: set[str] = set()
        self._fold_overlay = class_constants
        self._fold_shadow = runtime_bound
        # The scan mutates the body itself as it walks: a constant-folded
        # `if` splices its taken branch right after the statement being
        # scanned, so the loop's indexing picks the spliced statements up
        # next and every binding decision stays in exact source order. The
        # mutation also reaches the passes that iterate the body after the
        # scan (the method emission walk), so a method a conditional branch
        # defines registers and emits. The folded `if` statements themselves
        # are dead residue the scan strips when it finishes.
        scan_index = 0
        folded_ifs: list[ast.If] = []
        for stmt in node.body:
            scan_index += 1
            if _is_docstring(stmt) or isinstance(stmt, ast.Pass):
                continue
            try:
                if isinstance(stmt, ast.If):
                    # A constant-foldable condition resolves at scan time:
                    # the taken branch inlines and the other one is dead.
                    # The overlay observes the bindings the body made before
                    # the `if`, so the fold matches what the class namespace
                    # would compute at runtime for a genuinely constant test.
                    # A test the fold cannot prove keeps the honest fence,
                    # except the conventional TYPE_CHECKING guard: the name
                    # is false at runtime by construction, so the guard's
                    # body is dead and the else branch (or nothing) inlines.
                    # The convention only applies when the body itself never
                    # bound the name — a class-local of the same spelling
                    # decides through the fold like any other test.
                    truthy = _const_truthy(self._module_fold(stmt.test))
                    if (
                        truthy is None
                        and not thas(class_constants, "TYPE_CHECKING")
                        and not thas(runtime_bound, "TYPE_CHECKING")
                    ):
                        if _type_checking_guard(stmt.test):
                            truthy = False
                        elif _negated_type_checking_guard(stmt.test):
                            truthy = True
                    if truthy is not None:
                        taken = stmt.body if truthy else stmt.orelse
                        node.body[scan_index:scan_index] = list(taken)
                        folded_ifs.append(stmt)
                        continue
                if isinstance(stmt, ast.For):
                    # A compile-time loop over a constant iterable unrolls:
                    # per element the scan splices the loop-variable binding
                    # and a copy of the body right after this statement, so
                    # the same walk processes every unrolled statement in
                    # exact source order (issue #1774). The binding is an
                    # ordinary class-namespace assignment — constant elements
                    # fold it into the overlay, so a body computing over the
                    # loop variable evaluates the same way the runtime class
                    # body would, and the leaked final binding matches
                    # CPython's namespace by construction. The shapes the
                    # rewrite cannot prove keep the honest fence: a
                    # non-literal iterable, a tuple target, and break or
                    # continue (their compile-time truth is the loop's own
                    # control flow, which the splice cannot represent).
                    elems = None
                    if isinstance(stmt.iter, (ast.Tuple, ast.List)) and all(
                        isinstance(elt, ast.Constant) for elt in stmt.iter.elts
                    ):
                        elems = list(stmt.iter.elts)
                    has_jump = any(
                        isinstance(inner, (ast.Break, ast.Continue)) for part in stmt.body for inner in ast.walk(part)
                    )
                    has_def = any(
                        isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
                        for part in stmt.body
                        for inner in ast.walk(part)
                    )
                    if (
                        elems is not None
                        and isinstance(stmt.target, ast.Name)
                        and not has_jump
                        and not stmt.orelse
                        and not has_def
                    ):
                        splice: list[ast.stmt] = []
                        for elt in elems:
                            bind = ast.Assign(
                                targets=[ast.Name(id=stmt.target.id, ctx=ast.Store())],
                                value=copy.deepcopy(elt),
                            )
                            splice.append(bind)
                            for part in stmt.body:
                                splice.append(_substitute_name(copy.deepcopy(part), stmt.target.id, elt))
                        node.body[scan_index:scan_index] = splice
                        folded_ifs.append(stmt)
                        continue
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    if stmt.value is not None and deco != "dataclass":
                        if self._is_field_call(stmt.value):
                            # `field(...)` spells a dataclass field (issues
                            # #1279, #444); a plain class body is not a
                            # dataclass, so the call keeps its fence.
                            self.fail(stmt.value, "PS2002", "dataclasses.field lowers on a @dataclass only")
                        const = self._module_fold(stmt.value)
                        if const is None or tget(const, "kind") not in {"const", "tuple-const"}:
                            typ = self._annotation(stmt.annotation)
                            if _type_kind(typ) not in {"str", "int", "list", "dict", "dynval"}:
                                self.fail(stmt, "PS1204", "class fields are declared with an annotation and no value")
                            if stmt.target.id in seen or stmt.target.id in inherited_types:
                                self.fail(stmt, "PS2002", f"duplicate field {stmt.target.id}")
                            if stmt.target.id in cached_names:
                                self.fail(stmt, "PS2002", f"duplicate field {stmt.target.id}")
                            runtime_attrs.append((stmt.target.id, stmt))
                            seen.add(stmt.target.id)
                            continue
                        typ = self._annotation(stmt.annotation)
                        if _type_kind(typ) == "dynval":
                            # A dynval-annotated class attribute (issue #1226):
                            # the tagged cell has no const spelling, so the
                            # value lowers in the runtime-attribute pass like
                            # any other computed class body value and reads
                            # through the slot.
                            if stmt.target.id in seen or stmt.target.id in inherited_types:
                                self.fail(stmt, "PS2002", f"duplicate field {stmt.target.id}")
                            runtime_attrs.append((stmt.target.id, stmt))
                            seen.add(stmt.target.id)
                            continue
                        if tget(const, "kind") == "tuple-const":
                            # A fixed-shape tuple constant (issue #444): the
                            # class attribute holds the tuple, and the
                            # annotation must name the same shape.
                            if not self._is_tuple_annotation(typ):
                                # The annotation does not name a tuple: the
                                # value still has to match it (an `int`
                                # annotation over a tuple is the type
                                # mismatch the fence names).
                                self._expect(stmt, tacc(const, "type"), typ, stmt.target.id)
                                self.fail(stmt, "PS1204", "class fields are declared with an annotation and no value")
                            if len(tacc(const, "elems")) != len(tacc(self.classes[tacc(typ, "name")], "fields")):
                                self.fail(stmt, "PS2002", "a tuple default must match the annotation's shape")
                            for elem, frow in zip(
                                tacc(const, "elems"), tacc(self.classes[tacc(typ, "name")], "fields"), strict=True
                            ):
                                self._expect(stmt, tacc(elem, "type"), tacc(frow, "type"), stmt.target.id)
                        elif tget(typ, "optional"):
                            if _type_kind(tacc(const, "type")) != "none" and not types_equal(
                                tacc(const, "type"), tacc(typ, "elem")
                            ):
                                self.fail(stmt, "PS1003", f"{stmt.target.id} default is not {_show(typ)}")
                        else:
                            self._expect(stmt, tacc(const, "type"), typ, stmt.target.id)
                        class_constants[stmt.target.id] = const
                        const_types[stmt.target.id] = typ
                        continue
                    if stmt.target.id in seen or stmt.target.id in inherited_types:
                        self.fail(stmt, "PS2002", f"duplicate field {stmt.target.id}")
                    if stmt.target.id in cached_names:
                        self.fail(stmt, "PS2002", f"duplicate field {stmt.target.id}")
                    typ = self._annotation(stmt.annotation)
                    if _type_kind(typ) == "func":
                        self.fail(stmt, "PS2002", "callable fields are not lowered")
                    field: dict[str, Any] = {"name": stmt.target.id, "type": typ}
                    literal = self._literal_values(stmt.annotation)
                    if literal is not None:
                        # The Literal set of a field: the type erases to the
                        # base scalar, so the values survive on the IR field
                        # entry for the validation generator's membership
                        # check (issue #1666), the same seam the annotated
                        # metadata rides.
                        tset(field, "literal", literal)
                    annotated = self._annotated_metadata(stmt.annotation)
                    if annotated:
                        # Validation constraints ride the annotation (epic
                        # 1659, slice 1): the type erases them, so the
                        # statically analyzable metadata survives on the IR
                        # field entry for the validation generator.
                        tset(field, "annotated", annotated)

                    if stmt.value is not None:
                        saved_prelude = self.prelude
                        self.prelude = []
                        try:
                            # An Optional field takes `None` or a constant of its
                            # element type, boxed per construction like a def default.
                            # A fixed-shape tuple default stores its constant
                            # elements, not a materialized record: the generated
                            # init replays them per omitted argument.
                            if self._is_field_call(stmt.value):
                                # `field(default_factory=...)` (issue #1279): the
                                # per-instance default. The marker carries the
                                # factory, not a value, so the construction
                                # site replays it. `field(default=<constant>)`
                                # (issue #444) rides the same call with a
                                # marker that defers to this pass: the value
                                # lowers right here, against the annotation,
                                # the same rule the bare spelling follows.
                                default = self._field_default(stmt.value, typ)
                                # The `repr=`/`compare=`/`init=` flags (issue
                                # #452) ride the marker; each names whether the
                                # field joins the synthesized `__repr__` and
                                # `__eq__` or the constructor.
                                for flag_name in ("repr", "compare", "init"):
                                    if flag_name in default:
                                        tset(field, flag_name, bool(default[flag_name]))
                                if _record_kind(default) == "field-const-default":
                                    default = self._field_const_default(default, typ, stmt)
                            elif self._is_tuple_annotation(typ):
                                default = self._tuple_field_default(stmt.value, typ, stmt)
                            elif tget(typ, "kind") == "list" and isinstance(stmt.value, ast.Tuple):
                                # A variadic-tuple default (issue #2007):
                                # `tuple[X, ...] = ()`. The annotation
                                # carries the list representation, and the
                                # constant elements replay per construction
                                # exactly like the fixed-shape tuple
                                # default - the list is mutable, so sharing
                                # one object across instances would leak
                                # one instance's append into every other.
                                elems = []
                                for elt in stmt.value.elts:
                                    ev = self._expr(elt, tacc(typ, "elem"))
                                    self._expect(elt, tacc(ev, "type"), tacc(typ, "elem"), stmt.target.id)
                                    if _node_kind(ev) != "const":
                                        self.fail(elt, "PS2002", "a tuple default element must be a constant")
                                    elems.append(ev)
                                default = _tuple_default(elems, typ)
                            else:
                                default = self._fold_field_default(stmt.value, typ)
                                if default is None:
                                    default = self._expr(stmt.value, None if tget(typ, "optional") else typ)
                        finally:
                            self.prelude = saved_prelude
                        if _record_kind(default) == "factory-default":
                            # The factory default: the field takes the
                            # factory's value per construction, so the
                            # annotation drives the factory's result type.
                            self._check_factory_default(stmt, default, typ)
                            tset(field, "factory", default)
                        elif _type_kind(typ) == "dynval":
                            # A dynval field default (issue #1226): the value
                            # boxes into the tagged cell, so the default is
                            # the box call and not a const. It replays per
                            # construction like the tuple default does (a
                            # fresh cell per omitted argument,
                            # value-identical), so the const rule does not
                            # apply. The dataclass attribute is the CPython
                            # class-attribute fallback: the default is also
                            # the class attribute `C.v` reads, so it lands
                            # in `class_constants` as the box call (a fresh
                            # cell per read, value-identical).
                            class_constants[stmt.target.id] = default
                            const_types[stmt.target.id] = typ
                        elif _default_kind(default) not in {"const", "tuple-default"}:
                            self.fail(stmt, "PS2002", "a dataclass default must be a constant")
                        elif tget(typ, "optional"):
                            if _type_kind(tacc(default, "type")) != "none" and not types_equal(
                                tacc(default, "type"), tacc(typ, "elem")
                            ):
                                self.fail(stmt, "PS1003", f"{stmt.target.id} default is not {_show(typ)}")
                            tset(field, "optdefault", True)
                        elif _default_kind(default) != "tuple-default":
                            self._expect(stmt, tacc(default, "type"), typ, stmt.target.id)
                        if _record_kind(default) != "factory-default":
                            tset(field, "default", default)
                        seen_default = True
                    elif seen_default:
                        self.fail(stmt, "PS2002", "a non-default field follows a default")
                    elif any((thas(base_field, "default") or thas(base_field, "factory")) for base_field in inherited):
                        # The dataclass base (issue #452): CPython's rule
                        # spans base and child, so a required child field
                        # after a defaulted base field is the same
                        # TypeError CPython raises at class creation.
                        self.fail(stmt, "PS2002", "a non-default field follows a default")
                    seen.add(stmt.target.id)
                    fields.append(field)
                    continue
                if isinstance(stmt, ast.FunctionDef) or (isinstance(stmt, ast.AsyncFunctionDef) and coro.enabled()):
                    decos = {self._erased_deco_name(d) for d in stmt.decorator_list}
                    decos.discard(None)
                    if thas(decos, "abstractmethod"):
                        abstract_methods.add(stmt.name)
                    if thas(decos, "overload"):
                        # typing.overload declares the shape; only the final
                        # undecorated implementation lowers.
                        continue
                    if (protocol or thas(decos, "abstractmethod")) and self._declaration_only(stmt):
                        # `def f(self) -> T: ...` on a Protocol or an
                        # abstractmethod declares the method; there is no
                        # body to emit and no runtime check to honor. A
                        # plain instance-method declaration still leaves
                        # its signature behind as the closed-dispatch
                        # contract; decorated declaration shapes keep the
                        # old erasure.
                        unknown_decorators = [
                            d
                            for d in stmt.decorator_list
                            if self._erased_deco_name(d) is None and self._shadow_deco_name(d) is None
                        ]
                        if not unknown_decorators or all(
                            isinstance(d, ast.Name) and d.id == "property" for d in unknown_decorators
                        ):
                            declaration_methods.append(stmt)
                        continue
                    code = _REFUSED_HOOKS.get(stmt.name)
                    if code is not None:
                        self.fail(stmt, code, f"the {stmt.name} hook is refused by design")
                    kind = self._method_decorator(stmt)  # type: ignore[arg-type]
                    if stmt.name == "__init_subclass__" and kind == "method":
                        # CPython makes the hook an implicit classmethod
                        # (issue #1709): the first parameter binds the
                        # subclass under creation whatever its name. The
                        # subset keeps the explicit-classmethod naming rule,
                        # so the parameter is `cls` or the definition fences.
                        first = stmt.args.args[0].arg if stmt.args.args else ""
                        if first != "cls":
                            self.fail(
                                stmt,
                                "PS2002",
                                "__init_subclass__ is an implicit classmethod: its first parameter must be cls",
                            )
                        kind = "class"
                    if stmt.name == "__setattr__":
                        # D3 (issue #436): the hook lowers for one shape only,
                        # a plain instance method `def __setattr__(self,
                        # name: str, value: T) -> None`. The shape check is a
                        # body fence (the definition refuses, the class does
                        # not register), so an unshaped hook never leaves a
                        # half-collected class a write site can crash on. A
                        # decorated spelling, a wrong parameter list or a
                        # non-`None` return keeps the D1 refusal (PS4201):
                        # the signature never becomes dispatchable, so the
                        # refusal is not quietly lifted for a shape this
                        # lowering cannot call. A `@dataclass` class refuses
                        # the hook outright (PS2002): the generated
                        # `__init__` writes straight to the fields, where
                        # CPython routes every write through the hook, so
                        # the two would silently diverge.
                        if deco == "dataclass":
                            self.fail(
                                stmt,
                                "PS2002",
                                "a dataclass does not take a written __setattr__: the generated "
                                "__init__ writes straight to the fields, bypassing the hook",
                            )
                        if kind != "method":
                            self.fail(stmt, "PS4201", f"the {stmt.name} hook is refused by design")
                        hook_args = stmt.args.args
                        if (
                            len(hook_args) != 3
                            or hook_args[0].arg != "self"
                            or hook_args[1].arg != "name"
                            or hook_args[2].arg != "value"
                            or hook_args[1].annotation is None
                            or _maybe_type_kind(self._annotation(hook_args[1].annotation)) != "str"
                            or (stmt.returns is not None and _maybe_type_kind(self._annotation(stmt.returns)) != "none")
                        ):
                            self.fail(stmt, "PS4201", f"the {stmt.name} hook is refused by design")
                    if stmt.name == "__init__" and kind != "method":
                        self.fail(stmt, "PS1201", "decorators are not lowered")
                    if kind == "cached_property":
                        cached_props.append(stmt.name)
                        # The name is the compiler's: a same-named field or
                        # class constant would shadow the slot protocol.
                        if stmt.name in seen or stmt.name in inherited_types:
                            self.fail(stmt, "PS2002", f"cached property {stmt.name} clashes with a field")
                        cached_names.add(stmt.name)
                    if kind == "setter":
                        # D4a (issue #439): the setter attaches to the
                        # property the getter defined. A setter with no
                        # property getter (or one attaching to a name that
                        # is not a property) is the shape CPython also
                        # refuses, and a named fence here keeps the write
                        # sites from dispatching to nothing.
                        if not any(m.name == stmt.name and k == "property" for m, k in methods):
                            self.fail(stmt, "PS2002", f"no property {stmt.name} for the setter")
                    methods.append((stmt, kind))  # type: ignore[arg-type]
                    continue
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                    if stmt.targets[0].id in cached_names:
                        # A cached property owns the name (issue #440): a
                        # class-body assignment of it has no slot protocol.
                        self.fail(stmt, "PS2002", f"duplicate field {stmt.targets[0].id}")
                    const = self._module_fold(stmt.value)
                    if const is not None and tget(const, "kind") == "const":
                        class_constants[stmt.targets[0].id] = const
                        # The constant rebind is the newest binding: reads
                        # after it fold again, even when the name was a
                        # runtime attribute before.
                        runtime_bound.discard(stmt.targets[0].id)
                        continue
                    if stmt.targets[0].id not in inherited_types and (
                        stmt.targets[0].id not in seen
                        or stmt.targets[0].id in runtime_bound
                        or stmt.targets[0].id in class_constants
                    ):
                        # A runtime class attribute: the value lowers after the
                        # signature pass, and reads go through the slot. The
                        # type is proven when the value lowers. A rebind of a
                        # name the body already bound as a value (constant or
                        # runtime) appends its store in source order: the
                        # initializer runs the body's statements in order, so
                        # the slot observes exactly what the namespace held.
                        runtime_attrs.append((stmt.targets[0].id, stmt))
                        seen.add(stmt.targets[0].id)
                        runtime_bound.add(stmt.targets[0].id)
                        class_constants.pop(stmt.targets[0].id, None)
                        continue
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Subscript)
                ):
                    target = stmt.targets[0]
                    if isinstance(target.value, ast.Name) and (
                        target.value.id in runtime_bound
                        or (target.value.id in seen and target.value.id not in class_constants)
                    ):
                        # A mutation of a table the body already bound as a
                        # runtime attribute (issue #1774): the container is a
                        # reference type, so the store mutates the one object
                        # the class attribute names — the initializer runs it
                        # in source order with the assignments, exactly the
                        # namespace semantics the runtime class body would
                        # have. The loop keeps the statement kind-specific
                        # handling in the initializer lowering.
                        runtime_attrs.append((target.value.id, stmt))
                        continue
                self.fail(stmt, "PS1204", f"{type(stmt).__name__} in a class body is not lowered")
            except Fence as exc:
                self.caught.append(exc)
        if folded_ifs:
            node.body[:] = [entry for entry in node.body if entry not in folded_ifs]
        self._fold_overlay = None
        self._fold_shadow = None
        method_sigs: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
        kinds: dict[str, str] = {}
        owners: dict[str, str] = {}
        # D4a (issue #439): the property setters live beside the getters.
        # The getter keeps the property name (the read site resolves it);
        # the setter takes the mangled `name.__set__` spelling, so the two
        # bodies never collide in the emitted class record.
        setter_sigs: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
        setter_owners: dict[str, str] = {}
        # MRO order, first definer wins: a method resolves to the earliest
        # ancestor that defined it, which is the C3 answer for diamonds too.
        #
        # A cross-module base (issue #732) brings its inherited methods
        # through the export table, and the export records the definer, not
        # the class the consumer imported: `Mid`'s export says `get_x` is
        # owned by `Base`, two modules up. The ancestor's own MRO names that
        # definer, so the method is inherited with its real owner and the
        # emitted symbol stays `cls.{Base}.{method}`, the one the defining
        # module emits. Without the ancestor's MRO the method is dropped and
        # the call site has no body to call.
        for ancestor in mro[1:]:
            ancestor_info = self.classes.get(ancestor)
            if ancestor_info is None:
                continue
            ancestor_mro = tget(ancestor_info, "mro", [ancestor])
            for mname, sig in tacc(ancestor_info, "methods").items():
                owner = tacc(ancestor_info, "method_owner").get(mname)
                if mname in method_sigs:
                    continue
                if owner != ancestor and owner not in ancestor_mro:
                    continue
                if deco == "dataclass" and mname in {"__eq__", "__repr__"}:
                    # The dataclass base (issue #452): CPython regenerates
                    # the synthesized `__eq__` and `__repr__` on the child,
                    # over the whole field list, so the base's copies do not
                    # come through the MRO. A child that writes its own
                    # `__eq__`/`__repr__` keeps it (the MRO loop skips the
                    # names the child defines).
                    continue
                if sig[0] and tacc(sig[0][0], "name") == "self":
                    sig = ([_self_param(node.name), *sig[0][1:]], sig[1])
                tset(method_sigs, mname, sig)
                tset(kinds, mname, tacc(ancestor_info, "method_kind").get(mname, "method"))
                tset(owners, mname, owner if owner is not None else ancestor)
            # The setters follow the same MRO rule: the earliest ancestor
            # that defined a setter for a name owns the write path.
            for sname, sig in tget(ancestor_info, "setters", {}).items():
                if sname in setter_sigs:
                    continue
                tset(setter_sigs, sname, sig)
                tset(setter_owners, sname, tget(ancestor_info, "setter_owner", {}).get(sname, ancestor))
        wrote_init = False
        # A field fence leaves the field set unknown; a method signature fence
        # only drops that one method. Count each kind so the catalog pass can
        # tell them apart.
        body_fences = len(self.caught)
        sig_fences = 0
        # The signature fences a dependency module's class tolerates: the
        # method drops out of the record, so the class lowers without it.
        tolerated_sigs = 0
        setters: dict[str, tuple[ast.FunctionDef, list[dict[str, Any]], dict[str, Any]]] = {}
        for method, kind in methods:
            if self._resumable_shape_refused(method):
                # A resumable method whose body shape the frame pass refuses
                # (a nested def inside a generator, say) drops out of the
                # class the way a fenced module function follows: it does
                # not export, its siblings still do. The class and its
                # remaining methods keep lowering, and a call site of the
                # dropped method fences "not a method".
                self._tolerated_methods.append((node.name, method.name))
                continue
            try:
                if kind == "setter":
                    sig = self._coro_method_signature(method, node.name) or self._signature(method, node.name, "method")
                    setters[method.name] = (method, sig[0], sig[1])
                    setter_sigs[method.name] = sig
                    setter_owners[method.name] = node.name
                    continue
                method_sigs[method.name] = self._coro_method_signature(method, node.name) or self._signature(
                    method, node.name, kind
                )
                kinds[method.name] = kind
                owners[method.name] = node.name
                if method.name == "__init__":
                    wrote_init = True
            except Fence as exc:
                # A signature fence in a *dependency* module's class is a
                # property of the method, not of the class: the method drops
                # out of the class record (both passes), the class and its
                # other methods keep lowering, and a call site of the dropped
                # method fences "not a method" — the same rule a fenced
                # module function follows. The fence stays out of the
                # module's fence list: the module lowers, and the method is
                # simply not there (issue #415, the library receipt).
                #
                # The program's own classes keep today's strict rule: the
                # fence lands in the module fence list, both passes abort the
                # class export, and a shape the subset cannot spell is never
                # silently dropped from user code.
                if self.module_name in self.program_roots:
                    sig_fences += 1
                    tolerated_sigs += 1
                    self._tolerated_methods.append((node.name, method.name))
                    self._tolerated_method_fences.append(exc)
                else:
                    self.caught.append(exc)
                    sig_fences += 1
        contract_sigs: dict[str, tuple[list[dict[str, Any]], dict[str, Any]]] = {}
        for method in declaration_methods:
            try:
                contract_kind = self._method_decorator(method)
                contract_sigs[method.name] = self._signature(method, node.name, contract_kind)
                kinds[method.name] = contract_kind
            except Fence as exc:
                if self.module_name in self.program_roots:
                    sig_fences += 1
                    tolerated_sigs += 1
                    self._tolerated_methods.append((node.name, method.name))
                    self._tolerated_method_fences.append(exc)
                else:
                    self.caught.append(exc)
                    sig_fences += 1
        # The catalog pass still exports the shape when only method signatures
        # fenced: the fenced methods drop out and the rest resolves, the same
        # rule a fenced module function follows (it does not export, its
        # siblings still do). Without this, a mixin or base class with one
        # unlowerable annotation is invisible to every module that subclasses
        # it, and the import fences as "not exported by this package".
        #
        # The lowering pass keeps the strict abort for the program's own
        # classes, so an emitted class stays all-or-nothing there; a
        # dependency module's class lowers without the fenced method (the
        # tolerance above), so the abort only fires on a fence that is not a
        # tolerated method signature.
        if len(self.caught) > body_fences + (sig_fences - tolerated_sigs) or (
            sig_fences - tolerated_sigs and not self.cataloguing
        ):
            return
        init_fn = next((method for method, _kind in methods if method.name == "__init__"), None)
        if wrote_init and deco != "dataclass":
            # A written `__init__` is the field declaration the corpus
            # spells: `self.x = <param>` takes the parameter's annotated
            # type, `self.x: T = v` takes the annotation. Fields the class
            # body already named keep their declared type.
            if init_fn is not None:
                from pyscriptc.coro import is_generator as _scan_is_generator  # noqa: PLC0415  # local import avoids the cycle

                fields.extend(
                    self._init_fields(
                        init_fn,
                        tget(method_sigs, "__init__"),
                        {tacc(field, "name") for field in fields} | set(inherited_types),
                        const_types,
                        {method.name for method, _kind in methods if _scan_is_generator(method)},
                        methods,
                        method_sigs,
                        node.name,
                    )
                )
        # A method other than `__init__` may write a field the class body
        # declared as a constant attribute (`x: T = <const>`, issue
        # #444): the write creates the instance attribute, and the class
        # attribute keeps its own value. The field's type is the class
        # body's annotation, the same rule the `__init__` write follows.
        for method, _kind in methods:
            if method.name == "__init__":
                continue
            fields.extend(
                self._method_const_fields(
                    method,
                    {tacc(field, "name") for field in fields} | set(inherited_types),
                    const_types,
                )
            )
        # The generator-frame narrowing (issue #1925): a field the class
        # body annotated `Generator[T, S, R]`/`Iterator[T]` collapses to the
        # synthetic iterator cursor, but a constructor write
        # `self.x = counter()`/`self.x = self.make()` over a generator proves
        # the value is the coro frame. The field keeps the frame type, the
        # same rule `_narrows_to_generator` applies to locals, so reads
        # dispatch `next`/`send`/`throw` on the frame's real methods instead
        # of fencing on the cursor. The frame class itself only exists after
        # the coro transform; its name is fixed by the transform's spelling
        # and every consumer resolves the class after the transform has run.
        if init_fn is not None:
            from pyscriptc.coro import is_generator as _frame_is_generator  # noqa: PLC0415  # local import avoids the cycle

            gen_method_names = {method.name for method, _kind in methods if _frame_is_generator(method)}
            frame_writes: dict[str, str] = {}
            for stmt in ast.walk(init_fn):
                value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign)) else None
                targets = (
                    stmt.targets
                    if isinstance(stmt, ast.Assign)
                    else ([stmt.target] if isinstance(stmt, ast.AnnAssign) else [])
                )
                if not isinstance(value, ast.Call):
                    continue
                frame_name = None
                if isinstance(value.func, ast.Name):
                    frame_name = self.fn_gen_frames.get(value.func.id)
                elif (
                    isinstance(value.func, ast.Attribute)
                    and isinstance(value.func.value, ast.Name)
                    and value.func.value.id == "self"
                    and value.func.attr in gen_method_names
                ):
                    frame_name = f"gen.{node.name}.{value.func.attr}"
                if frame_name is None:
                    continue
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        frame_writes[target.attr] = frame_name
            for field in fields:
                frame_name = frame_writes.get(tacc(field, "name"))
                if frame_name is None:
                    continue
                typ = tacc(field, "type")
                collapsed = (
                    typ is not None
                    and not isinstance(typ, (str, int, bool, list))
                    and (
                        tget(typ, "kind") == "iter"
                        or (
                            tget(typ, "kind") == "class"
                            and isinstance(tget(typ, "name"), str)
                            and bool(self.classes.get(tget(typ, "name"), {}).get("iterator"))
                        )
                    )
                )
                if collapsed:
                    tset(field, "type", {"kind": "class", "name": frame_name})
        # The cached properties' hidden struct slots (issue #440): the value
        # slot rides the getter's proven return type, the flag is the one
        # byte `ps_alloc`'s calloc zero-fills (false = never computed). The
        # slots join the class's struct layout after the declared fields, so
        # the declared layout is never reordered; `own_fields` stays the
        # declared set, so `__repr__`, the dataclass `__eq__` and the export
        # table never see them.
        hidden_fields: list[dict[str, Any]] = []
        # The declared fields of this class and of its dataclass bases:
        # the set the dataclass rules read (the constructor, the
        # `__repr__` and the `__eq__`). The hidden slots stay out of it.
        declared_fields: list[dict[str, Any]] = []
        for name in cached_props:
            sig = method_sigs.get(name)
            if sig is None:
                continue
            ret = sig[1]
            if not self._cached_slot_type(ret):
                self.fail(node, "PS2002", f"cached property {name} needs a storable return type")
            hidden_fields.append({"name": f"__cached_{name}", "type": ret})
            hidden_fields.append({"name": f"__cached_{name}_set", "type": _leaf_type("bool")})
        generated: str | None = None
        generated_eq = False
        generated_repr = False
        init_target: str | None = None
        seed_init = (
            deco != "dataclass"
            and not wrote_init
            and not thas(method_sigs, "__init__")
            and any(tacc(field, "name") in class_constants for field in fields)
        )
        if seed_init:
            # The class body spells a constant attribute and a method
            # writes it: the instance slot needs the constant before the
            # write, the CPython class-attribute fallback. The class has
            # no written `__init__`, so the seeding one is synthesized
            # (issue #444).
            tset(method_sigs, "__init__", ([_self_param(node.name)], _leaf_type("none")))
            tset(kinds, "__init__", "method")
            tset(owners, "__init__", node.name)
            generated = "const-seed"
        if deco == "dataclass":
            if wrote_init:
                self.fail(node, "PS2002", "a dataclass does not take a written __init__")
            # The dataclass base (issue #452): the base's fields are the
            # constructor's leading parameters, so the child's own fields
            # follow them. CPython's rule is the whole field list in
            # order, so a required field after a defaulted one is the same
            # fence the base-less dataclass has.
            # The cached-property hidden slots (issue #440) are struct
            # slots, not dataclass fields: they ride the layout but not
            # the constructor, the `__repr__` or the `__eq__`, so the
            # dataclass rules below see only the declared set.
            all_fields = [*inherited, *fields]
            declared_fields = list(all_fields)
            params = [_self_param(node.name)]
            init_excluded: list[dict[str, Any]] = []
            for field in all_fields:
                if tget(field, "init") is False:
                    # `field(init=False)` (issue #452): the field is not a
                    # constructor parameter. CPython's generated `__init__`
                    # writes the field's default (or calls the factory) and
                    # takes no argument for it.
                    init_excluded.append(field)
                    continue
                param: dict[str, Any] = {"name": tacc(field, "name"), "type": tacc(field, "type")}
                if thas(field, "default"):
                    tset(param, "default", tacc(field, "default"))
                    if tget(field, "optdefault"):
                        tset(param, "optdefault", True)
                if thas(field, "factory"):
                    # The per-instance default (issue #1279): the
                    # construction site that omits the argument calls the
                    # factory, so every instance gets its own value.
                    tset(param, "factory", tacc(field, "factory"))
                params.append(param)
            tset(method_sigs, "__init__", (params, _leaf_type("none")))
            tset(kinds, "__init__", "method")
            tset(owners, "__init__", node.name)
            generated = "dataclass"
            if (
                not thas(method_sigs, "__eq__")
                and all_fields
                and all(
                    self._eq_comparable_field(tacc(field, "type"), current=node.name)
                    for field in all_fields
                    if tget(field, "compare", True)
                )
            ):
                # The dataclass `__eq__` (issue #1279): CPython synthesizes
                # it, so the signature is registered here, in the collect
                # pass, and the compare sites find it before the body pass
                # lowers the method. A written `__eq__` wins. A field the
                # chain cannot spell keeps the identity fallback. A field
                # spelled `field(compare=False)` (issue #452) drops out of
                # the chain, so it needs no compare.
                eq_params = [
                    _self_param(node.name),
                    {"name": "other", "type": _class_type(node.name)},
                ]
                tset(method_sigs, "__eq__", (eq_params, _leaf_type("bool")))
                tset(kinds, "__eq__", "method")
                tset(owners, "__eq__", node.name)
                generated_eq = True
            if (
                not thas(method_sigs, "__repr__")
                and not thas(method_sigs, "__str__")
                and all(self._reprable_field(tacc(field, "type")) for field in all_fields if tget(field, "repr", True))
            ):
                # The dataclass `__repr__` (issue #2255 probe fidelity):
                # CPython synthesizes it, so the signature is registered
                # here, in the collect pass, exactly like the `__eq__`
                # above - the always-compiles entry probe dispatches
                # print(u) through it before `_lower_class` runs. A
                # written `__repr__` or `__str__` wins, as in CPython.
                tset(method_sigs, "__repr__", ([_self_param(node.name)], _leaf_type("str")))
                tset(kinds, "__repr__", "method")
                tset(owners, "__repr__", node.name)
                generated_repr = True
        elif not wrote_init and thas(method_sigs, "__init__") and not seed_init:
            if fields:
                self.fail(node, "PS1001", f"{node.name} needs __init__")
            init_owner = tacc(owners, "__init__")
            if init_owner in chain:
                # The primary chain shares the emitted init: cls.{C}.__init__
                # is a trampoline to the first class in the MRO that emits it.
                init_target = init_owner
                for name in mro[1:]:
                    xinfo = self.classes.get(name)
                    if xinfo is None:
                        continue
                    if thas(tacc(xinfo, "methods"), "__init__") and (
                        name == init_owner or not thas(tget(xinfo, "chain", {name}), init_owner)
                    ):
                        init_target = name
                        break
                tset(
                    method_sigs,
                    "__init__",
                    (
                        [_self_param(node.name), *tacc(method_sigs, "__init__")[0][1:]],
                        _leaf_type("none"),
                    ),
                )
                tset(kinds, "__init__", "method")
                tset(owners, "__init__", node.name)
                generated = "forward"
            # Otherwise the secondary base's init is monomorphized at emit
            # time: the definer's FunctionDef is re-lowered as cls.{C}.__init__
            # with self typed C, since C's layout is not a prefix extension of
            # the secondary base's.
        elif parent is not None and fields and not wrote_init:
            self.fail(node, "PS1001", f"{node.name} needs __init__")
        if deco == "dataclass":
            # A field default is also the class attribute CPython leaves
            # behind, so `C.x` reads it like any other class constant.
            for field in fields:
                default = tget(field, "default")
                if default is not None and tget(default, "kind") == "const":
                    class_constants[tacc(field, "name")] = default
        exception = bool(base and (_base_kind(base) == "exception" or (parent and tget(parent, "exception"))))
        info: dict[str, Any] = {
            "fields": [*inherited, *fields, *hidden_fields],
            "own_fields": fields,
            "declared_fields": declared_fields or fields,
            "constants": class_constants,
            "const_types": const_types,
            "methods": method_sigs,
            "contract_methods": contract_sigs,
            "method_kind": kinds,
            "method_owner": owners,
            "setters": setter_sigs,
            "setter_owner": setter_owners,
            "setter_defs": setters,
            "base": parent_name,
            "mro": mro,
            "chain": chain,
            "node": node,
            "class_id": self._class_ids.assign(node.name),
        }
        if cached_props:
            # The cached properties of this class (issue #440): the read
            # site calls the synthesized accessor, and the accessor owns
            # the one-shot compute.
            tset(info, "cached_props", cached_props)
        if generated is not None:
            tset(info, "generated_init", generated)
            tset(info, "init_target", init_target)
        if generated_eq:
            tset(info, "generated_eq", True)
        if generated_repr:
            tset(info, "generated_repr", True)
        if exception:
            tset(info, "exception", True)
            tset(info, "exc_code", self.exc_n)
            self.exc_n += 1
            # The parent code lets the runtime walk the same parent chain the
            # builtins use, so a user class matches `except Exception` and
            # `except <its builtin base>` without a precomputed code list.
            tset(info, "exc_parent", self._exception_parent_code(base, parent_name))
        if type_params:
            tset(info, "typevars", type_params)
        if protocol:
            tset(info, "protocol", True)
        capable = abc_base or bool(parent is not None and tget(parent, "abstract_capable"))
        if not capable:
            for extra in bases[1:]:
                capable = capable or bool(tget(self.classes.get(tacc(extra, "name"), {}), "abstract_capable"))
        if capable:
            tset(info, "abstract_capable", True)
        if abstract_methods:
            tset(info, "abstract_methods", sorted(abstract_methods))
        if runtime_attrs:
            # The class-body assignments whose value the compiler computes.
            # They lower after the signature pass (the value may call a
            # module function), into the class's initializer.
            tset(info, "runtime_attrs", runtime_attrs)
        self.classes[node.name] = info

    def _init_fields(
        self,
        fn: ast.FunctionDef,
        sig: tuple[list[dict[str, Any]], dict[str, Any]] | None,
        taken: set[str],
        const_types: dict[str, dict[str, Any]] | None = None,
        gen_methods: set[str] | None = None,
        methods: list[tuple[ast.FunctionDef, str]] | None = None,
        method_sigs: dict[str, Any] | None = None,
        class_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fields a written `__init__` proves by `self.<name>` targets.

        `self.x = <param>` takes the parameter's annotated type;
        `self.x: T = v` takes the annotation (the value's own check runs
        in the body pass). Names the class body or a base already
        declared are skipped: the declared type wins and a mismatch
        fences at the write.

        `self.x = <value>` (a literal, a call, any value that is not a
        parameter) takes the type of the class body's `x: T` declaration
        when the class body has one (issue #444): a plain class's
        `x: T = <constant>` is a class attribute in CPython, and the
        annotation still names the type the instance field carries. The
        write then shadows the class attribute, the same rule CPython's
        instance dictionary follows.
        """
        found: list[dict[str, Any]] = []
        seen = set(taken)
        const_types = const_types or {}
        if sig is None:
            return found
        params = sig[0]
        arg_types: dict[str, dict[str, Any]] = {}
        plain = list(fn.args.posonlyargs) + list(fn.args.args)
        for index, arg in enumerate(plain):
            if index < len(params):
                arg_types[arg.arg] = tacc(params[index], "type")
        for stmt in ast.walk(fn):
            target: ast.expr | None = None
            typ: dict[str, Any] | None = None
            if isinstance(stmt, ast.AnnAssign) and stmt.value is not None and isinstance(stmt.target, ast.Attribute):
                target = stmt.target
                try:
                    typ = self._annotation(stmt.annotation)
                except Fence:
                    continue
            elif isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Attribute):
                target = stmt.targets[0]
                if isinstance(stmt.value, ast.Name):
                    typ = arg_types.get(stmt.value.id)
                    if typ is None:
                        # `self.mode = DEFAULTS` where DEFAULTS is a module
                        # constant or a slot-backed global: the binding's own
                        # type is the field's type, the same self-evident
                        # shape the literal arm follows (issue #1890). The
                        # class body's annotation still wins when it exists -
                        # the fallback below runs after this arm.
                        const = self.constants.get(stmt.value.id)
                        if const is not None and tget(const, "kind") == "const":
                            const_type = tget(const, "type")
                            if (const_type is not None and not isinstance(const_type, (str, int, bool, list))) and tget(
                                const_type, "kind"
                            ):
                                typ = const_type
                        if typ is None:
                            slot = self.global_slots.get(stmt.value.id)
                            if slot is not None and tget(slot, "active"):
                                slot_type = tget(slot, "type")
                                if (
                                    slot_type is not None and not isinstance(slot_type, (str, int, bool, list))
                                ) and tget(slot_type, "kind"):
                                    typ = slot_type
                            if typ is None and slot is not None:
                                # A constructor call over literal arguments
                                # (`DEFAULTS = set([1, 2])`) types at scan
                                # time even though the slot itself types in
                                # the deferred pass: the derivation is
                                # recorded on the slot by the call-assign
                                # scan (issue #1890).
                                ctor_type = tget(slot, "ctor_type")
                                if (
                                    ctor_type is not None and not isinstance(ctor_type, (str, int, bool, list))
                                ) and tget(ctor_type, "kind"):
                                    typ = ctor_type
                elif isinstance(stmt.value, ast.Constant):
                    # A literal is self-evidently typed: `self.count = 0`
                    # can only carry an int. This is not the inference the
                    # subset refuses - it is the constant's own type, the
                    # same answer the literal has in every other position.
                    # bool before int: True is a bool constant in the ast.
                    typ = _CONST_FIELD_TYPES.get(type(stmt.value.value))
                elif (
                    isinstance(stmt.value, ast.UnaryOp)
                    and isinstance(stmt.value.op, (ast.USub, ast.UAdd))
                    and isinstance(stmt.value.operand, ast.Constant)
                ):
                    # `self.x = -1` spells a negated literal: the sign does
                    # not change the type.
                    typ = _CONST_FIELD_TYPES.get(type(stmt.value.operand.value))
                elif (
                    isinstance(stmt.value, ast.Call)
                    and isinstance(stmt.value.func, ast.Name)
                    and (stmt.value.func.id in EXCEPTIONS or stmt.value.func.id in RESERVED_EXCEPTIONS)
                ):
                    # `self.err = ValueError(tag)`: the constructor-as-value
                    # is self-evidently an exception record, the same rule
                    # the literal arm follows (issue #1750).
                    typ = {"kind": "exc"}
                elif _empty_container_value(stmt.value):
                    # `self.tags = []` / `self.x = list()`: the empty
                    # container carries no element type, but the mutation
                    # writes the class's own methods make on the field do -
                    # the same accumulated-type proof the function-local
                    # display gets (#483), scoped to the class boundary:
                    # `self.x` in a method is self-evidently this class's
                    # field, no cross-function resolution needed. Writes
                    # through an instance outside the class stay out of the
                    # proof; the field keeps the class-body fallback.
                    typ = self._field_container_write_type(stmt.value, target.attr, methods, method_sigs, class_name)
                    if typ is None:
                        typ = const_types.get(target.attr)
                else:
                    # A value that is neither a parameter nor a literal: the
                    # class body's annotation is the only type the field has.
                    typ = const_types.get(target.attr)
                    if typ is None and isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name):
                        # `self.x = make()` where make is a same-module
                        # function with an annotated return: in the compile-
                        # native subset the return annotation is checked, so
                        # the field carries exactly what the callee declares
                        # (issue #1925). The scan-time return table the
                        # module driver builds ahead of the class scan makes
                        # the answer visible here; anything outside the shape
                        # (an unscanned or imported callee, a method call)
                        # keeps the class-body fallback, which is usually no
                        # type.
                        ret = self.fn_return_types.get(stmt.value.func.id)
                        if (ret is not None and not isinstance(ret, (str, int, bool, list))) and tget(ret, "kind"):
                            typ = ret
                if (
                    typ is not None
                    and not isinstance(typ, (str, int, bool, list))
                    and isinstance(stmt.value, ast.Name)
                    and stmt.value.id in arg_types
                    and methods
                ):
                    # `self.tags = tags` where the constructor parameter is a
                    # bare `list`/`dict`/`set` annotation: the any-element
                    # type admits nothing, but the mutation writes the rest
                    # of the module makes on the field prove the element
                    # type exactly the way the empty-display arm proves it.
                    # The narrowing lands on the parameter's own signature
                    # type as well as the field - the two must agree or the
                    # assignment mismatches - and the body checker's own
                    # call-site validation then enforces the refined type on
                    # every constructor argument, so the inference cannot
                    # admit a wrongly-typed container. Scalar elements only:
                    # the scan refuses everything else by construction.
                    tkind = tget(typ, "kind")
                    elem_any = False
                    bare_kind = None
                    if tkind in ("list", "set"):
                        et = tget(typ, "elem")
                        elem_any = tget(et, "kind") in (None, "any")
                        bare_kind = "set" if tkind == "set" else "list"
                        if tkind == "set" and not tget(typ, "set"):
                            bare_kind = "set"
                    elif tkind == "dict":
                        et = tget(typ, "value")
                        kt = tget(typ, "key")
                        elem_any = tget(et, "kind") in (None, "any") or tget(kt, "kind") in (None, "any")
                        bare_kind = "dict"
                    if elem_any and bare_kind is not None:
                        inferred = self._field_container_write_type(
                            stmt.value, target.attr, methods, method_sigs, class_name, kind_override=bare_kind
                        )
                        if inferred is not None:
                            plain_names = [a.arg for a in list(fn.args.posonlyargs) + list(fn.args.args)]
                            pindex = plain_names.index(stmt.value.id) if stmt.value.id in plain_names else -1
                            if pindex >= 0 and self._ctor_call_sites_consistent(
                                class_name, pindex, stmt.value.id, inferred, methods
                            ):
                                typ = inferred
                                if pindex < len(params):
                                    prec = params[pindex]
                                    tset(prec, "type", copy.deepcopy(inferred))

                if isinstance(stmt.value, ast.Call):
                    # `self.gen = counter()` / `self.gen = self.make()` where
                    # the callee is a generator: the value is the coro frame,
                    # not the annotation's iterator cursor (issue #1925). The
                    # narrowing mirrors `_narrows_to_generator` for locals: an
                    # unwritten type or the collapsed iterator spelling both
                    # give way to the frame, so reads dispatch `next`/`send`
                    # on the frame's real methods. The frame class only exists
                    # after the coro transform, but its name is fixed by the
                    # transform's spelling and every consumer resolves the
                    # class after the transform has run.
                    frame_name = None
                    if isinstance(stmt.value.func, ast.Name):
                        frame_name = self.fn_gen_frames.get(stmt.value.func.id)
                    elif (
                        isinstance(stmt.value.func, ast.Attribute)
                        and isinstance(stmt.value.func.value, ast.Name)
                        and stmt.value.func.value.id == "self"
                        and gen_methods is not None
                        and stmt.value.func.attr in gen_methods
                        and self.function
                    ):
                        frame_name = f"gen.{self.function}.{stmt.value.func.attr}"
                    if frame_name is not None:
                        collapsed = (
                            typ is not None
                            and not isinstance(typ, (str, int, bool, list))
                            and (
                                typ.get("kind") == "iter"
                                or (
                                    typ.get("kind") == "class"
                                    and isinstance(typ.get("name"), str)
                                    and bool(self.classes.get(typ["name"], {}).get("iterator"))
                                )
                            )
                        )
                        if typ is None or collapsed:
                            typ = {"kind": "class", "name": frame_name}
                if typ is None:
                    continue
            else:
                continue
            if not isinstance(target, ast.Attribute):
                continue
            if not (isinstance(target.value, ast.Name) and target.value.id == "self"):
                continue
            name = target.attr
            if name in seen:
                continue
            seen.add(name)
            found.append({"name": name, "type": copy.deepcopy(typ)})
        return found

    def _ctor_call_sites_consistent(
        self,
        class_name: str | None,
        pindex: int,
        pname: str,
        inferred: dict[str, Any],
        methods: list[tuple[ast.FunctionDef, str]] | None,
    ) -> bool:
        """Whether every constructor call the scan can see passes an
        argument consistent with the narrowed parameter type.

        The narrowing is only sound when no caller can smuggle a
        wrongly-elemented container past it: the teardown walker reads
        the static element kind, so a str list inside a list[int] field
        would be released as integers (a leak) or worse. A call the scan
        cannot type refuses the whole narrowing - the field keeps the
        bare annotation and nothing changes, the leak-safe direction.
        """
        if class_name is None:
            return False
        elem_kind = tget(tget(inferred, "elem"), "kind") or tget(tget(inferred, "value"), "kind")
        key_kind = tget(tget(inferred, "key"), "kind")

        def _scalar_kind(node: ast.expr, ptypes: dict[str, str]) -> str | None:
            if isinstance(node, ast.Constant):
                ct = _CONST_FIELD_TYPES.get(type(node.value))
                return tget(ct, "kind") if ct else None
            if (
                isinstance(node, ast.UnaryOp)
                and isinstance(node.op, (ast.USub, ast.UAdd))
                and isinstance(node.operand, ast.Constant)
            ):
                ct = _CONST_FIELD_TYPES.get(type(node.operand.value))
                return tget(ct, "kind") if ct else None
            if isinstance(node, ast.Name):
                return ptypes.get(node.id)
            if isinstance(node, ast.BinOp):
                lk = _scalar_kind(node.left, ptypes)
                rk = _scalar_kind(node.right, ptypes)
                if lk == "int" and rk == "int":
                    return "int"
                if lk in ("int", "float") and rk in ("int", "float"):
                    return "float"
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("int", "float", "str", "bool")
            ):
                return node.func.id
            return None

        def _fn_scalar_types(fnode: ast.FunctionDef) -> dict[str, str]:
            out: dict[str, str] = {}
            for arg in list(fnode.args.posonlyargs) + list(fnode.args.args) + list(fnode.args.kwonlyargs):
                if arg.annotation is None:
                    continue
                try:
                    atype = self._annotation(arg.annotation)
                except Fence:
                    continue
                akind = tget(atype, "kind")
                if akind in _SCALAR_WRITE_KINDS:
                    out[arg.arg] = akind
            for node in ast.walk(fnode):
                if (
                    isinstance(node, (ast.For, ast.AsyncFor))
                    and isinstance(node.target, ast.Name)
                    and isinstance(node.iter, ast.Call)
                    and isinstance(node.iter.func, ast.Name)
                    and node.iter.func.id == "range"
                ):
                    out.setdefault(node.target.id, "int")
            return out

        def _arg_consistent(arg: ast.expr, ptypes: dict[str, str]) -> bool:
            if _empty_container_value(arg):
                return True
            if isinstance(arg, (ast.List, ast.Set)):
                if not tget(inferred, "kind") == "list":
                    return False
                for elt in arg.elts:
                    if _scalar_kind(elt, ptypes) != elem_kind:
                        return False
                return True
            if isinstance(arg, ast.Dict):
                if tget(inferred, "kind") != "dict":
                    return False
                for k, v in zip(arg.keys, arg.values, strict=True):
                    if k is None or v is None:
                        return False
                    if key_kind and _scalar_kind(k, ptypes) != key_kind:
                        return False
                    if _scalar_kind(v, ptypes) != elem_kind:
                        return False
                return True
            return False

        bodies: list[ast.FunctionDef] = []
        if methods:
            bodies.extend(method for method, _kind in methods)
        module_stmts = getattr(self, "_module_stmts", None) or []
        for item in module_stmts:
            # Every function at any depth - methods of sibling classes and
            # nested factories included - is a scope a constructor call can
            # hide in. A call outside all of them (module top level) is
            # checked with no local type knowledge, so only displays of
            # constants pass there.
            for node in ast.walk(item):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    bodies.append(node)
        seen_bodies: set[int] = set()
        uniq_bodies: list[ast.FunctionDef] = []
        for body in bodies:
            if id(body) not in seen_bodies:
                seen_bodies.add(id(body))
                uniq_bodies.append(body)
        bodies = uniq_bodies

        for stmt in module_stmts:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for node in ast.walk(stmt):
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == class_name:
                        arg_node = None
                        call_pos = pindex - 1
                        if 0 <= call_pos < len(node.args):
                            arg_node = node.args[call_pos]
                        else:
                            for kw in node.keywords:
                                if kw.arg == pname:
                                    arg_node = kw.value
                                    break
                        if arg_node is not None and not _arg_consistent(arg_node, {}):
                            return False

        for body in bodies:
            ptypes = _fn_scalar_types(body)
            for node in ast.walk(body):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == class_name):
                    continue
                arg_node = None
                call_pos = pindex - 1
                # The constructor call's positional arguments exclude the
                # `self` the signature's plain list carries first.
                if 0 <= call_pos < len(node.args):
                    arg_node = node.args[call_pos]
                else:
                    for kw in node.keywords:
                        if kw.arg == pname:
                            arg_node = kw.value
                            break
                if arg_node is None:
                    continue
                if not _arg_consistent(arg_node, ptypes):
                    return False
        return True

    def _field_container_write_type(
        self,
        value: ast.expr,
        field_name: str,
        methods: list[tuple[ast.FunctionDef, str]] | None,
        method_sigs: dict[str, Any] | None,
        class_name: str | None = None,
        kind_override: str | None = None,
    ) -> dict[str, Any] | None:
        """The container type a field's empty display accumulates in-class.

        The field scan's own proof: `self.x = []` says nothing about the
        element type, but `self.x.append(v)` in any method of the same
        class does - `self` is self-evidently this class's instance, so the
        scan needs no cross-function resolution. Every contributing write
        must type self-evidently (a constant, or a parameter the method's
        own signature annotates) and agree on one scalar kind; a write the
        scan cannot type, a mutation shape that does not match the display
        (`setdefault` on a list display), a non-scalar element, or mixed
        kinds all refuse, and the field keeps the class-body fallback.
        Writes through instances outside the class's own methods stay out
        of the proof entirely.
        """
        kind = _container_value_kind(value)
        if kind is None:
            kind = kind_override
        if kind is None or not methods:
            return None
        method_sigs = method_sigs or {}

        def _param_types(method: ast.FunctionDef) -> dict[str, dict[str, Any]]:
            sig = tget(method_sigs, method.name)
            if not isinstance(sig, tuple) or not sig:
                return {}
            params = sig[0]
            out: dict[str, dict[str, Any]] = {}
            if isinstance(params, list):
                for param in params:
                    ptype = tacc(param, "type")
                    if (ptype is not None and not isinstance(ptype, (str, int, bool, list))) and tget(ptype, "kind"):
                        out[str(tacc(param, "name"))] = ptype
            return out

        def _write_type(node: ast.expr, ptypes: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
            if isinstance(node, ast.Constant):
                return _CONST_FIELD_TYPES.get(type(node.value))
            if (
                isinstance(node, ast.UnaryOp)
                and isinstance(node.op, (ast.USub, ast.UAdd))
                and isinstance(node.operand, ast.Constant)
            ):
                return _CONST_FIELD_TYPES.get(type(node.operand.value))
            if isinstance(node, ast.Name):
                ptype = ptypes.get(node.id)
                if ptype is not None:
                    return ptype
            if isinstance(node, ast.BinOp):
                # `i * 2` and kin: arithmetic over integers is self-evidently
                # an int, the same literal-rule proof the constant arm
                # carries. Mixed int/float arithmetic floats.
                ltype = _write_type(node.left, ptypes)
                rtype = _write_type(node.right, ptypes)
                lk = tget(ltype, "kind")
                rk = tget(rtype, "kind")
                if lk == "int" and rk == "int" and not isinstance(node.op, (ast.Div,)):
                    return {"kind": "int"}
                if lk in ("int", "float") and rk in ("int", "float"):
                    return {"kind": "float"}
            return None

        def _self_field(node: ast.expr) -> bool:
            return (
                isinstance(node, ast.Attribute)
                and node.attr == field_name
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
            )

        elem_kinds: list[str] = []
        key_kinds: list[str] = []
        failed = False

        def _scan_node(node: ast.AST, ptypes: dict[str, dict[str, Any]], is_field_ref: Any) -> None:
            """One mutation-write candidate against the field. A mismatched
            shape or an untypable value poisons the whole proof."""
            nonlocal failed
            if failed:
                return
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and is_field_ref(node.func.value):
                attr = node.func.attr
                if attr == "append":
                    if kind != "list" or len(node.args) != 1:
                        failed = True
                        return
                    wtype = _write_type(node.args[0], ptypes)
                    if wtype is None:
                        failed = True
                        return
                    elem_kinds.append(str(tget(wtype, "kind")))
                elif attr == "add":
                    if kind != "set" or len(node.args) != 1:
                        failed = True
                        return
                    wtype = _write_type(node.args[0], ptypes)
                    if wtype is None:
                        failed = True
                        return
                    elem_kinds.append(str(tget(wtype, "kind")))
                elif attr == "setdefault":
                    if kind != "dict" or len(node.args) != 2:
                        failed = True
                        return
                    ktype = _write_type(node.args[0], ptypes)
                    vtype = _write_type(node.args[1], ptypes)
                    if ktype is None or vtype is None:
                        failed = True
                        return
                    key_kinds.append(str(tget(ktype, "kind")))
                    elem_kinds.append(str(tget(vtype, "kind")))
            elif isinstance(node, ast.Assign) and len(node.targets) == 1:
                target0 = node.targets[0]
                if isinstance(target0, ast.Subscript) and is_field_ref(target0.value) and kind in ("list", "dict"):
                    vtype = _write_type(node.value, ptypes)
                    if vtype is None:
                        failed = True
                        return
                    elem_kinds.append(str(tget(vtype, "kind")))
                    if kind == "dict":
                        ktype = _write_type(target0.slice, ptypes)
                        if ktype is None:
                            failed = True
                            return
                        key_kinds.append(str(tget(ktype, "kind")))

        for method, _kind in methods:
            ptypes = _param_types(method)
            for node in ast.walk(method):
                _scan_node(node, ptypes, _self_field)
            if failed:
                return None

        if class_name is not None:
            # The module pass: writes through instances outside the class's
            # own methods join the proof when the object is self-evidently
            # this class - an annotated parameter (`def process(rec: Rec)`)
            # or a local bound once by the constructor and never rebound.
            # Anything looser (a rebind, a constructor behind a call the
            # scan cannot read) simply contributes no evidence; the proof
            # stands or falls on what it can prove.
            stmts = getattr(self, "_module_stmts", None) or []

            def _fn_ptypes(fn: ast.FunctionDef) -> dict[str, dict[str, Any]]:
                out: dict[str, dict[str, Any]] = {}
                for arg in list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs):
                    if arg.annotation is None:
                        continue
                    try:
                        atype = self._annotation(arg.annotation)
                    except Fence:
                        continue
                    if (atype is not None and not isinstance(atype, (str, int, bool, list))) and tget(atype, "kind"):
                        out[arg.arg] = atype
                return out

            def _is_class_type(typ: Any) -> bool:
                return (
                    typ is not None
                    and not isinstance(typ, (str, int, bool, list))
                    and tget(typ, "kind") == "class"
                    and tget(typ, "name") == class_name
                )

            for item in stmts:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                fn_types = _fn_ptypes(item)
                # A `for x in range(...)` induction variable is self-evidently
                # an int - the same literal-rule proof the constant arm
                # carries, since range() yields exactly ints in the subset.
                for node in ast.walk(item):
                    if (
                        isinstance(node, (ast.For, ast.AsyncFor))
                        and isinstance(node.target, ast.Name)
                        and isinstance(node.iter, ast.Call)
                        and isinstance(node.iter.func, ast.Name)
                        and node.iter.func.id == "range"
                        and node.target.id not in fn_types
                    ):
                        fn_types[node.target.id] = {"kind": "int"}
                instance_names = {name for name, typ in fn_types.items() if _is_class_type(typ)}
                ctor_names: set[str] = set()
                rebound: set[str] = set()
                for node in ast.walk(item):
                    if (
                        isinstance(node, ast.Assign)
                        and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                    ):
                        target_name = node.targets[0].id
                        if (
                            isinstance(node.value, ast.Call)
                            and isinstance(node.value.func, ast.Name)
                            and node.value.func.id == class_name
                            and target_name not in ctor_names
                        ):
                            ctor_names.add(target_name)
                        elif target_name in ctor_names or target_name in instance_names:
                            rebound.add(target_name)
                    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                        if node.target.id in ctor_names or node.target.id in instance_names:
                            rebound.add(node.target.id)
                instance_names -= rebound
                instance_names |= ctor_names - rebound
                if not instance_names:
                    continue

                def _inst_field(node: ast.expr, names: frozenset[str] = frozenset(instance_names)) -> bool:
                    return (
                        isinstance(node, ast.Attribute)
                        and node.attr == field_name
                        and isinstance(node.value, ast.Name)
                        and node.value.id in names
                    )

                for node in ast.walk(item):
                    _scan_node(node, fn_types, _inst_field)
                if failed:
                    return None

        if not elem_kinds:
            return None
        if len(set(elem_kinds)) != 1 or elem_kinds[0] not in _SCALAR_WRITE_KINDS:
            return None
        elem = {"kind": elem_kinds[0]}
        if kind == "list":
            return {"kind": "list", "elem": elem}
        if kind == "set":
            return {"kind": "list", "elem": elem, "set": True}
        if not key_kinds or len(set(key_kinds)) != 1 or key_kinds[0] not in _SCALAR_WRITE_KINDS:
            return None
        return {"kind": "dict", "key": {"kind": key_kinds[0]}, "value": elem}

    def _method_const_fields(
        self,
        fn: ast.FunctionDef,
        taken: set[str],
        const_types: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Fields a non-init method proves by `self.<constant name>` writes.

        Only the class body's constant attributes take part: `x: T =
        <const>` declares the type, and the method's `self.x = ...`
        creates the instance attribute over it (issue #444). A write to
        a name the class body never declared has no type and stays
        fenced at the write site, the rule every other undeclared
        attribute write follows.
        """
        found: list[dict[str, Any]] = []
        for stmt in ast.walk(fn):
            if not (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Attribute)
                and isinstance(stmt.targets[0].value, ast.Name)
                and stmt.targets[0].value.id == "self"
                and stmt.targets[0].attr in const_types
                and stmt.targets[0].attr not in taken
            ):
                continue
            name = stmt.targets[0].attr
            taken.add(name)
            found.append({"name": name, "type": copy.deepcopy(const_types[name])})
        return found

    def _mro_chain(self, node: ast.ClassDef, bases: list[dict[str, str]]) -> tuple[list[str], set[str]]:
        """C3 linearization of the bases, plus the primary-base spine.

        `mro` is method-resolution order: the first class in it that defined a
        method owns it. `chain` is the base[0] spine — a class on it sees its
        ancestors' fields as a literal layout prefix, so their methods are
        shared; anything off it is monomorphized per class at emit time.
        """
        base_names = [tacc(base, "name") for base in bases]
        seqs = [list(tget(self.classes.get(name, {}), "mro", [name])) for name in base_names]
        seqs.append(list(base_names))
        mro = [node.name]
        while True:
            head = next((seq[0] for seq in seqs if seq and all(seq[0] not in other[1:] for other in seqs)), None)
            if head is None:
                if any(seqs):
                    self.fail(node, "PS2002", "an inconsistent method resolution order")
                break
            mro.append(head)
            for seq in seqs:
                if seq and seq[0] == head:
                    seq.pop(0)
        chain = {node.name}
        if base_names:
            chain |= tget(self.classes.get(base_names[0], {}), "chain", {base_names[0]})
        return mro, chain

    def _emit_owner(self, class_name: str, method: str) -> str:
        """The class that emitted `cls.{?}.{method}` for a `class_name` receiver.

        Walks the MRO: the owner itself emits the method, and every class
        whose primary chain does not contain the owner emits its own
        monomorphized copy. The first MRO class qualifying wins.
        """
        info = self.classes[class_name]
        owner = tget(info, "method_owner", {}).get(method, class_name)
        for name in tget(info, "mro", [class_name]):
            xinfo = self.classes.get(name)
            if xinfo is None or not thas(tacc(xinfo, "methods"), method):
                continue
            if name == owner or not thas(tget(xinfo, "chain", {name}), owner):
                return name
        return owner

    def _dunder_call(
        self,
        node: ast.AST,
        receiver: dict[str, Any],
        name: str,
        args: list[dict[str, Any]],
        span: dict[str, Any],
    ) -> dict[str, Any] | None:
        """`receiver.__x__(*args)` as a direct class-method call, or None.

        None means the class never defined the dunder as a plain method; the
        caller keeps its existing fence. Signature checks stay here so every
        dispatch site reports the same arity/type failures.
        """
        class_name = tacc(tacc(receiver, "type"), "name")
        info = self.classes.get(class_name)
        if info is None:
            return None
        sig = tacc(info, "methods").get(name)
        if sig is None:
            sig = self._contract_method_sig(class_name, name)
        if sig is None:
            return None
        if tget(info, "method_kind", {}).get(name, "method") != "method":
            return None
        params, ret = sig
        if len(params) - 1 != len(args):
            self.fail(node, "PS2003", f"{class_name}.{name} takes {len(params) - 1} argument(s)")
        for arg, param in zip(args, params[1:], strict=True):
            self._expect(node, tacc(arg, "type"), tacc(param, "type"), f"{class_name}.{name} argument")
        want = {
            "__str__": "str",
            "__repr__": "str",
            "__len__": "int",
            "__eq__": "bool",
            "__ne__": "bool",
            "__lt__": "bool",
            "__le__": "bool",
            "__gt__": "bool",
            "__ge__": "bool",
            "__contains__": "bool",
            "__bool__": "bool",
            "__hash__": "int",
            "__format__": "str",
        }.get(name)
        if want is not None and _type_kind(ret) != want:
            self.fail(node, "PS1003", f"{class_name}.{name} returns {_show(ret)}, not {want}")
        if name == "__exit__" and not _exit_returns_bool(ret):
            self.fail(node, "PS1003", f"{class_name}.__exit__ returns {_show(ret)}, not bool")
        sig = (params, ret)
        entries, mismatch = self._virtual_dispatch_entries(class_name, name, sig)
        if mismatch is not None:
            self.fail(
                node,
                "PS2001",
                f"{class_name}.{name} has a closed-world override on {mismatch} with a different signature",
            )
        if entries:
            return self._virtual_dispatch_prepared(span, receiver, class_name, name, sig, entries, args)
        emit = self._emit_owner(class_name, name)
        return _function_call(f"cls.{emit}.{name}", [receiver, *args], ret, span)

    def _exc_str_dispatch(self, node: ast.AST, receiver: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
        """`str(e)` over a bound user exception value: the class's `__str__`.

        The handler binding carries the class name on the exc type; a
        class that defines `__str__` answers it (CPython calls
        `type(e).__str__(e)` first), and anything else — a builtin
        exception, a handler over several classes — keeps the base
        message the runtime record holds.
        """
        class_name = tget(tacc(receiver, "type"), "name")
        if not class_name or tget(tacc(receiver, "type"), "optional"):
            return None
        info = self.classes.get(class_name)
        if info is None or not tget(info, "exception"):
            return None
        if self._definer(class_name, "__str__") is None:
            return None
        # The call's receiver is the class instance the exception record
        # carries as its payload: the `__str__` body reads `self.path`
        # off the instance, and the runtime record is not the instance.
        # The payload load is the same one the attribute read uses.
        instance = self._abi_call(
            "builtins",
            "exc.payload",
            [receiver],
            {"kind": "class", "name": class_name},
            "ps_exc_payload",
            span,
        )
        return self._dunder_call(node, instance, "__str__", [], span)

    def _opt_print(self, arg: dict[str, Any], node: ast.AST, span: dict[str, Any]) -> dict[str, Any] | None:
        """print of a tagged optional: the payload's str or `None`.

        CPython prints `x` as `str(x)` and `None` for a missing value
        (`lineof` answers `int | None`). The tag decides; the payload
        lowers through the same scalar/class print walk. None means the
        payload shape is not printable and the caller keeps its fence.
        """
        typ = tacc(arg, "type")
        elem = tget(typ, "elem")
        if not isinstance(elem, dict) and not hasattr(elem, "kind"):
            return None
        res = self._temp("optprint")
        tset(self.locals, res, {"kind": "str"})
        self.prelude.append(_assign_node(res, _const_str("None", span), span))
        tag = _attr_node(arg, "_tag", {"kind": "bool"}, span)
        inner: dict[str, Any] | None = None
        if _type_kind(elem) in {"str", "int", "float", "bool", "bytes"}:
            inner = self._as_str(_attr_node(arg, "_val", elem, span), node)
        elif _type_kind(elem) == "union":
            # The empty optional has no `_val` payload at all. Keep the whole
            # union pin/projection dispatch inside the present branch; preparing
            # it in the outer prelude would dereference the absent payload.
            body = self._union_str_statements(_attr_node(arg, "_val", elem, span), res, node, span)
            self.prelude.append(_if_node(tag, body, [], span))
            return _name_node(res, {"kind": "str"}, span)
        elif _type_kind(elem) == "class" and not tget(elem, "optional"):
            inner = self._dunder_call(
                node, _attr_node(arg, "_val", elem, span), "__str__", [], span
            ) or self._dunder_call(node, _attr_node(arg, "_val", elem, span), "__repr__", [], span)
        elif _type_kind(elem) == "exc":
            dispatched = self._exc_str_dispatch(node, _attr_node(arg, "_val", elem, span), span)
            inner = (
                dispatched
                if dispatched is not None
                else _builtin_call("str", [_attr_node(arg, "_val", elem, span)], {"kind": "str"}, span)
            )
        if inner is None:
            return None
        self.prelude.append(_if_node(tag, [_assign_node(res, inner, span)], [], span))
        return _name_node(res, {"kind": "str"}, span)

    def _definer(self, class_name: str, name: str) -> str | None:
        """The first mro class defining `name` as a plain method, or None.

        The `_emit_owner` rule: a dunder bound as an attribute, decorated,
        a `staticmethod` or a `classmethod` counts as undefined.
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        # A class record without an mro of its own (a generator frame
        # class, an exported record) still defines its own methods, so the
        # empty list falls back to the class itself.
        for ancestor in tget(info, "mro") or [class_name]:
            xinfo = self.classes.get(ancestor)
            if xinfo is None:
                continue
            if (
                tacc(xinfo, "methods").get(name) is not None
                and tget(xinfo, "method_kind", {}).get(name, "method") == "method"
            ):
                return ancestor
        return None

    def _class_in_chain(self, a: str, b: str) -> bool:
        """True when `b` sits in `a`'s c3 mro (a and b share one chain)."""
        info = self.classes.get(a)
        if info is None:
            return False
        return thas(tget(info, "mro", [a]), b)

    def _class_accepts(self, definer: str, name: str, operand: str) -> bool:
        """True when the definer's dunder parameter accepts the operand class.

        The parameter annotation must be the operand class itself or an
        ancestor of it; the checker rejects the `other: object` spelling
        that would need narrowing, so no annotation means no match.
        """
        info = self.classes.get(definer)
        if info is None:
            return False
        sig = tacc(info, "methods").get(name)
        if sig is None:
            return False
        params, _ret = sig
        if len(params) < 2:
            return False
        param = tacc(params[1], "type")
        if tget(param, "kind") != "class":
            return False
        pname = str(tget(param, "name"))
        return pname == operand or self._class_in_chain(operand, pname)

    def _compare_dispatch(
        self,
        node: ast.AST,
        op: str,
        left: dict[str, Any],
        right: dict[str, Any],
        span: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Protocol dispatch for the compare family on class operands.

        The fixed order of decision 2026-11-23: the subclass-priority
        reflected call, the left definer of the op's dunder, the right
        class's reflected dunder with swapped operands, else None (the
        caller applies the identity fallback or fences). `==` passes
        `__eq__`/`__eq__`, `!=` `__ne__`/`__ne__` (falling back to the
        `==` result's negation when no user `__ne__` resolves), `<` maps
        to `__lt__`/`__gt__` and so on.
        """
        table = {
            "==": ("__eq__", "__eq__"),
            "!=": ("__ne__", "__ne__"),
            "<": ("__lt__", "__gt__"),
            "<=": ("__le__", "__ge__"),
            ">": ("__gt__", "__lt__"),
            ">=": ("__ge__", "__le__"),
        }
        if op not in table:
            return None
        dunder, reflected = table[op]
        lname = str(tget(tacc(left, "type"), "name"))
        rname = str(tget(tacc(right, "type"), "name"))
        ldef = self._definer(lname, dunder)
        rdef = self._definer(rname, dunder)
        if op == "!=" and ldef is None and rdef is None:
            # object.__ne__ negates the == result; == goes through this
            # same order.
            eq = self._compare_dispatch(node, "==", left, right, span)
            if eq is None:
                return None
            return _unary_node("not", eq, {"kind": "bool"}, span)
        if lname != rname and self._class_in_chain(rname, lname):
            # rname subclasses lname: CPython's subclass priority tries the
            # reflected call first when the definers differ.
            if rdef is not None and rdef != ldef and self._class_accepts(rdef, dunder, lname):
                called = self._dunder_call(node, right, dunder, [left], span)
                if called is not None:
                    return called
        if ldef is not None and self._class_accepts(ldef, dunder, rname):
            called = self._dunder_call(node, left, dunder, [right], span)
            if called is not None:
                return called
        if op == "!=":
            if rdef is not None and self._class_accepts(rdef, dunder, lname):
                called = self._dunder_call(node, right, dunder, [left], span)
                if called is not None:
                    return called
            eq = self._compare_dispatch(node, "==", left, right, span)
            if eq is None:
                return None
            return _unary_node("not", eq, {"kind": "bool"}, span)
        if rdef is not None and self._class_accepts(rdef, reflected, lname):
            called = self._dunder_call(node, right, reflected, [left], span)
            if called is not None:
                return called
        return None

    def _pin_operand(self, expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """Pin a lowered operand to a temp so the protocol call reads it
        once; both compare arms and the bool test see the same value."""
        temp = self._temp("proto")
        tset(self.locals, temp, tacc(expr, "type"))
        self.prelude.append(_assign_node(temp, expr, span))
        return _name(temp, tacc(expr, "type"), span)

    def _truthy_dispatch(self, node: ast.AST, expr: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
        """Truthiness of a class operand: the `__bool__` definer, else the
        `__len__` definer against zero, else None (the caller keeps the
        constant-True default the decision spells)."""
        if tget(tacc(expr, "type"), "optional") or tget(tacc(expr, "type"), "island"):
            return None
        name = str(tacc(tacc(expr, "type"), "name"))
        if self._definer(name, "__bool__") is None and self._definer(name, "__len__") is None:
            return None
        ref = self._pin_operand(expr, span)
        if self._definer(name, "__bool__") is not None:
            called = self._dunder_call(node, ref, "__bool__", [], span)
            if called is not None:
                return called
        called = self._dunder_call(node, ref, "__len__", [], span)
        if called is not None:
            return _compare("!=", called, _const_int(0, span), span)
        return None

    def _hash_dispatch(self, node: ast.AST, arg: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
        """`hash(x)` on a class operand: the `__hash__` definer with -1
        mapped to -2, the unhashable fence for an eq-without-hash class,
        else None (the emit's identity hash answers)."""
        name = str(tacc(tacc(arg, "type"), "name"))
        if self._definer(name, "__hash__") is None:
            eqdef = self._definer(name, "__eq__")
            if eqdef is not None:
                self.fail(node, "PS2004", f"hash({name}) is refused: the class defines __eq__ without __hash__")
            return None
        called = self._dunder_call(node, arg, "__hash__", [], span)
        if called is None:
            return None
        int_t: dict[str, Any] = {"kind": "int"}
        # CPython reserves -1 for its own error slot and maps the result to
        # -2. Our int is i64 (divergence 1), so CPython's wider fold-through
        # cannot occur and every other value passes through verbatim.
        pinned = self._pin_operand(called, span)
        neg_one = _compare("==", pinned, _const_int(-1, span), span)
        mapped = _binary_int("-", pinned, _const_int(1, span), span)
        temp = self._temp("hashmap")
        tset(self.locals, temp, int_t)
        self.prelude.append(
            _if_node(neg_one, [_assign_node(temp, mapped, span)], [_assign_node(temp, pinned, span)], span)
        )
        return _name(temp, int_t, span)

    def _lower_factories(self, info: dict[str, Any]) -> None:
        """Lower the callable factories of one class into callable values.

        The class-body collect pass runs before the module's function
        signatures are known, so a factory that names a module function
        could not be lowered there. The class body pass runs after, so the
        callable value is built here and stored on the `__init__` parameter
        the construction site replays.
        """
        params = tget(tget(info, "methods", {}), "__init__")
        if params is None:
            return
        # The `__init=False` fields (issue #452) carry no parameter, so
        # their factory rides the field row instead of a parameter row.
        markers: list[dict[str, Any]] = []
        for param in params[0]:
            marker = tget(param, "factory")
            if marker is not None:
                markers.append(marker)
        for field in tget(info, "fields", []):
            marker = tget(field, "factory")
            if marker is not None:
                markers.append(marker)
        for marker in markers:
            ast_node = factory_ast(marker)
            if ast_node is None:
                continue
            field_type = marker_type(marker)
            # `default_factory=ClassName` (issue #452): a class is a
            # callable, so the factory replays the zero-argument
            # construction at the site that omits the field. The field's
            # annotation names the class, so no callable value is lowered.
            factory_node = factory_ast(marker)
            class_name = factory_node.id if isinstance(factory_node, ast.Name) else None
            if (
                class_name is not None
                and not tget(field_type, "optional")
                and _type_kind(field_type) == "class"
                and str(tget(field_type, "name")) == class_name
                and class_name in self.classes
            ):
                tset(marker, "class_ctor", class_name)
                tset(marker, "factory_ast", None)
                continue
            ret = field_type
            if tget(ret, "optional"):
                ret = tacc(ret, "elem")
            ftype = {"kind": "func", "params": [], "return": ret}
            saved_prelude = self.prelude
            self.prelude = []
            try:
                value = self._expr(ast_node, ftype)
            finally:
                self.prelude = saved_prelude
            if _node_type_kind(value) != "func":
                self.fail(ast_node, "PS2002", "default_factory takes a callable with no parameters")
            if tacc(_node_type(value), "params"):
                self.fail(ast_node, "PS2003", "default_factory takes no arguments")
            tset(marker, "factory", value)
            tset(marker, "factory_ast", None)

    def _resumable_shape_refused(self, method: ast.FunctionDef) -> bool:
        """True when a resumable method's body shape is outside today's scope.

        The frame pass (the generator machinery) refuses a body shape it
        cannot suspend through: a nested def inside a generator, a `return`
        inside a `try`, a `yield` as an expression. The refusal is a property
        of the method, not of the class: the method drops out of the class
        record and the class and its other methods keep lowering. The check
        is the frame pass's own shape rule, read without the refusal.
        """
        from pyscriptc.coro import _shape_error, is_generator  # noqa: PLC0415  # local import avoids the cycle

        if not is_generator(method):
            return False
        shape = _shape_error(method)
        return shape is not None

    def _lower_class(self, node: ast.ClassDef, emit_name: str | None = None) -> dict[str, Any] | None:
        own = emit_name or node.name
        info = self.classes[own]
        if tget(info, "enum"):
            return self._lower_enum(node, own, info)
        self._lower_factories(info)
        own_names = {tacc(field, "name") for field in tget(info, "own_fields", tacc(info, "fields"))}
        methods: list[dict[str, Any]] = []
        setter_defs = tget(info, "setter_defs", {})
        setter_stmts = {id(entry[0]) for entry in setter_defs.values()}
        for stmt in node.body:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            self.method_nodes.setdefault((own, stmt.name), stmt)
            if tacc(info, "method_owner").get(stmt.name) != own:
                continue
            # A property setter's def is not a `methods` member (D4a, issue
            # #439): the setter loop below emits it under the mangled name.
            # The getter and the setter share the property name, so the
            # def's identity is what tells them apart.
            if id(stmt) in setter_stmts:
                continue
            # A method whose signature fenced (the collect pass dropped it
            # from the class record) does not lower: the class keeps its
            # remaining methods and the call site fences "not a method".
            if (own, stmt.name) in self._tolerated_methods:
                continue
            emitted = self._emit_class_method(own, stmt, info, own_names)
            if emitted is not None:
                methods.append(emitted)
        for mname in tacc(info, "methods"):
            # Monomorphize inherited instance methods whose owner sits off the
            # primary chain: the owner's fields are not a layout prefix of this
            # class, so its body is re-lowered with self typed as this class.
            owner = tacc(info, "method_owner").get(mname, own)
            if owner == own or thas(tget(info, "chain", {own}), owner):
                continue
            if tacc(info, "method_kind").get(mname, "method") not in {"method", "property"}:
                continue
            owner_node = tget(self.classes.get(owner, {}), "node")
            if owner_node is None:
                # Monomorphizing an off-spine method needs the owner's body.
                # A same-module owner carries that AST in its class record;
                # a cross-module export deliberately carries only the shape.
                # Re-reading the subclass body here would silently drop the
                # method, so refuse the class instead of crashing or emitting
                # a partial record. Under the boxed fallback the class joins
                # the island floor, where CPython resolves the real MRO.
                self.fail(
                    node,
                    "PS2002",
                    f"{own}.{mname} needs the body of cross-module base method {owner}.{mname}",
                )
            ostmt = next(
                (stmt for stmt in owner_node.body if isinstance(stmt, ast.FunctionDef) and stmt.name == mname),
                None,
            )
            if ostmt is None:
                continue
            emitted = self._emit_class_method(own, ostmt, info, own_names)
            if emitted is not None:
                methods.append(emitted)
        # D4a (issue #439): the property setters lower under their mangled
        # name, so the write site can call `cls.{C}.{name}.__set__`.
        for sname, (sstmt, sparams, sret) in tget(info, "setter_defs", {}).items():
            emitted = self._emit_class_method(
                own, sstmt, info, own_names, emit_name=_setter_method_name(sname), sig=(sparams, sret)
            )
            if emitted is not None:
                methods.append(emitted)
        for sname in tget(info, "setters", {}):
            owner = tget(info, "setter_owner", {}).get(sname, own)
            if owner == own or thas(tget(info, "chain", {own}), owner):
                continue
            sdefs = tget(self.classes.get(owner, {}), "setter_defs", {})
            entry = sdefs.get(sname)
            if entry is None:
                continue
            emitted = self._emit_class_method(
                own, entry[0], info, own_names, emit_name=_setter_method_name(sname), sig=(entry[1], entry[2])
            )
            if emitted is not None:
                methods.append(emitted)
        if self.caught:
            return None
        generated = self._generated_method(node, info)
        if generated is not None:
            methods.append(generated)
        generated_repr = self._generated_repr(node, info)
        if generated_repr is not None:
            methods.append(generated_repr)
        generated_eq = self._generated_eq(node, info)
        if generated_eq is not None:
            methods.append(generated_eq)
        # The cached-property accessors (issue #440): one method per cached
        # property, after the getter itself, so the emitter's function list
        # carries both.
        for name in tget(info, "cached_props", []):
            accessor = self._cached_accessor(node, info, name)
            if accessor is not None:
                methods.append(accessor)
        record = {
            "name": own,
            "fields": tacc(info, "fields"),
            "methods": methods,
            "span": span_of(node, self.filename),
        }
        if tget(info, "exception"):
            # The runtime registers the class so `except` matches it through
            # the same parent chain the builtins use.
            tset(record, "exception", True)
            tset(record, "exc_code", tacc(info, "exc_code"))
            tset(record, "exc_parent", tget(info, "exc_parent", tacc(EXCEPTIONS, "Exception")))
        return record

    def _lower_enum(self, node: ast.ClassDef, own: str, info: dict[str, Any]) -> dict[str, Any] | None:
        """The class record an enum's methods emit (issue #451).

        CPython attaches an enum's methods to the enum class, so every
        member answers them. The enum class has no instance layout (the
        member is the value itself), so the record carries only the
        methods: the emitter spells each one `cls.{Enum}.{method}`, the
        same shape a normal class method takes.
        """
        own_names: set[str] = set()
        methods: list[dict[str, Any]] = []
        for stmt in node.body:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if tacc(info, "method_owner").get(stmt.name) != own:
                continue
            emitted = self._emit_class_method(own, stmt, info, own_names)
            if emitted is not None:
                methods.append(emitted)
        if self.caught:
            return None
        if not methods:
            return None
        return {
            "name": own,
            "fields": [],
            "methods": methods,
            "span": span_of(node, self.filename),
        }

    def _emit_class_method(
        self,
        class_name: str,
        stmt: ast.FunctionDef,
        info: dict[str, Any],
        own_names: set[str],
        emit_name: str | None = None,
        sig: tuple[list[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Lower one method body for `cls.{class_name}.{stmt.name}`.

        The definer's FunctionDef is reused verbatim; `self` and `super()`
        resolve against `class_name`'s layout while `method_owner` still names
        the defining class (CPython's __class__ cell for super()).

        A property setter (D4a, issue #439) lowers under the mangled
        `emit_name` spelling, so the getter and the setter never collide
        in the emitted class record; `sig` carries the setter's own
        signature, which the class map does not keep under the property
        name.
        """
        self.function = f"{class_name}.{stmt.name}"
        self.temp_n = 0
        self.prelude = []
        # boxed:begin
        self.island_modules = {}
        self.island_class_handles = {}
        # boxed:end
        self.fn_globals = self._globals_for(stmt.body)
        # D3 (issue #436): a write to `self.<field>` inside the hook stores
        # straight to the field, bypassing the hook, so the hook body does
        # not re-enter itself.
        saved_in_setattr_hook = self.in_setattr_hook
        self.in_setattr_hook = stmt.name == "__setattr__"
        if sig is None:
            params, ret = tacc(info, "methods")[stmt.name]
            kind = tacc(info, "method_kind").get(stmt.name, "method")
        else:
            params, ret = sig
            kind = "method"
        is_enum = bool(tget(info, "enum"))
        if kind == "class":
            # The cls row rides the emitted signature; the body reads the id
            # through `self.cls_class`, not through a local (issue #447).
            params = [{"name": "cls", "type": _leaf_type("int")}, *params]
        elif is_enum:
            # An enum method's `self` is the member (issue #451), and the
            # lowered member is the value itself, so the row keeps the value
            # kind the signature pass gave it.
            pass
        elif params and tacc(params[0], "name") == "self":
            params = [_self_param(class_name), *params[1:]]
        # A generator method's body lowers under the None-returning resume
        # signature; the outward frame type rides in the method signature.
        params, ret = self._coro_method_body_sig(class_name, stmt.name, params, ret)
        self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
        self.frozen_names = set()
        self.fn_body = list(stmt.body)
        if kind in {"method", "property"} and not is_enum:
            tset(self.locals, "self", _class_type(class_name))
        # A classmethod body lowers with the receiver class named: `cls`
        # reads the compile-time class id (issue #447, divergence 10).
        saved_cls_class = self.cls_class
        self.cls_class = class_name if kind == "class" else None
        # Function-local imports rebind module names: snapshot the
        # compile-time binding tables so they restore when the body ends.
        saved_bindings = dict(self.bindings)
        saved_aliases = dict(self.type_aliases)
        saved_declared = set(self.declared)
        saved_typevars = dict(self.typevars)
        saved_bounds = dict(self.typevar_bounds)
        try:
            body = self._body(list(stmt.body))
        finally:
            self.cls_class = saved_cls_class
            self.bindings = saved_bindings
            self.type_aliases = saved_aliases
            self.declared = saved_declared
            self.typevars = saved_typevars
            self.typevar_bounds = saved_bounds
            self.in_setattr_hook = saved_in_setattr_hook
        if self.caught:
            # The method body fenced. A body fence in a *dependency* module's
            # class is a property of the method, not of the class: the method
            # drops out of the class record, the class and its other methods
            # keep lowering, and a call site of the dropped method fences
            # "not a method" — the same rule a fenced module function follows
            # (issue #415, the library receipt: a package class whose one
            # method is outside the lowered subset still lowers, and the
            # program uses the methods that are there).
            #
            # The program's own classes keep the strict abort: user code is
            # the whole-tree rule, and a fence there still refuses, so a
            # shape the subset cannot spell is never silently dropped.
            if self.module_name in self.program_roots:
                for fence in self.caught:
                    import os as _os

                    if tget(_os.environ, "PYSC_DBG_TOL"):
                        print(
                            "BODYFENCE", class_name, stmt.name, fence.code, fence.message, file=__import__("sys").stderr
                        )
                    self._tolerated_method_fences.append(fence)
                self._tolerated_methods.append((class_name, stmt.name))
                self.caught = []
            return None
        if stmt.name == "__init__":
            assigned = _assigned_fields(stmt.body)
            missing = sorted(own_names - assigned)
            if missing:
                self.fail(stmt, "PS1001", f"__init__ does not assign {', '.join(missing)}")
            body = self._seed_const_fields(class_name, info, body, span_of(stmt, self.filename))
        if _type_kind(ret) != "none" and not _always_returns(body):
            self.fail(stmt, "PS1004", f"{stmt.name} can fall off the end and return None")
        return self._method_ir(emit_name or stmt.name, params, ret, body, span_of(stmt, self.filename))

    def _drain_frame_methods(self, lowered_classes: list[dict[str, Any]], fences: list[Fence]) -> None:
        """Lower every queued frame-specialized copy of a method.

        A generator frame passed into an iterator-shaped method parameter
        needs the method's own slot to carry the frame's layout, not the
        synthetic `iter_` cursor ({seq, idx}): the cursor read as a frame
        dereferences the frame's fields as a list cell and segfaults
        (issue #441). The copy is the same body with one parameter's type
        replaced by the frame type, so the copied body's `for`/`next()`
        dispatch on the frame's real `__iter__`/`__next__` methods.

        The copy is a method of the same class under its own name, so the
        original method keeps its own signature and the two coexist: a
        call site that passes a frame calls the copy, every other call
        site calls the original.
        """
        while self.frame_method_queue:
            class_name, owner, method, emit, stmt, slot, frame_t = self.frame_method_queue.pop(0)
            info = self.classes.get(class_name)
            if info is None:
                continue
            sig = tacc(info, "methods").get(method)
            if sig is None:
                continue
            params = [param for param in sig[0] if tacc(param, "name") != "self"]
            if slot >= len(params):
                fences.append(Fence("PS2002", "the frame parameter is gone", span_of(stmt, self.filename), method))
                continue
            self.function = f"{class_name}.{emit}"
            self.temp_n = 0
            self.prelude = []
            # boxed:begin
            self.island_modules = {}
            self.island_class_handles = {}
            # boxed:end
            self.caught = []
            self.fn_globals = self._globals_for(stmt.body)
            self.fn_nonlocals = set()
            self.captures = {}
            copy_params = [dict(param) for param in params]
            tset(copy_params[slot], "type", frame_t)
            copy_params = [_self_param(class_name), *copy_params]
            ret = sig[1]
            self.frame_sig = (copy_params, ret)
            self.locals = {tacc(param, "name"): tacc(param, "type") for param in copy_params}
            self.frozen_names = set()
            self.fn_body = list(stmt.body)
            saved_bindings = dict(self.bindings)
            saved_aliases = dict(self.type_aliases)
            saved_declared = set(self.declared)
            saved_typevars = dict(self.typevars)
            saved_bounds = dict(self.typevar_bounds)
            saved_cls_class = self.cls_class
            self.cls_class = None
            try:
                body = self._body(list(stmt.body))
            finally:
                self.cls_class = saved_cls_class
                self.bindings = saved_bindings
                self.type_aliases = saved_aliases
                self.declared = saved_declared
                self.typevars = saved_typevars
                self.typevar_bounds = saved_bounds
                self.frame_sig = None
            if self.caught:
                fences.extend(self.caught)
                continue
            record = self._method_ir(emit, copy_params, ret, body, span_of(stmt, self.filename))
            target = next((cls for cls in lowered_classes if tacc(cls, "name") == class_name), None)
            if target is None:
                fences.append(
                    Fence("PS2002", "the frame-specialized method has no class", span_of(stmt, self.filename), method)
                )
                continue
            tacc(target, "methods").append(record)

    def _seed_const_fields(
        self, class_name: str, info: dict[str, Any], body: list[dict[str, Any]], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Seed the instance fields whose class body spells a constant.

        `class C: x: int = 1` is a class attribute in CPython, and an
        instance read of `x` falls back to it until the instance writes
        its own. The lowered class is a struct, so the fallback is a
        store: the `__init__` prologue writes the constant into the field
        slot, and the body's `self.x = ...` overwrites it (issue #444).
        Only the fields the body proves (every own field must be
        assigned) take a seed, so a class attribute nothing writes keeps
        its compile-time read.
        """
        constants = tget(info, "constants") or {}
        self_type = _class_type(class_name)
        seeds: list[dict[str, Any]] = []
        for field in tget(info, "own_fields", []):
            const = constants.get(tacc(field, "name"))
            if const is None or tget(const, "kind") != "const":
                continue
            if tget(tacc(field, "type"), "optional") and (
                _type_kind(tacc(const, "type")) == "none"
                or types_equal(tacc(const, "type"), tacc(tacc(field, "type"), "elem"))
            ):
                # The class attribute holds the Optional's unwrapped value
                # (`None` or the element, CPython's class dictionary) and
                # the field slot holds the boxed cell: seed the cell with
                # the attribute's value (issue #444).
                seeds.append(
                    _setattr_node(
                        _name("self", self_type, span),
                        tacc(field, "name"),
                        self._opt_box(
                            None if _type_kind(tacc(const, "type")) == "none" else const, tacc(field, "type"), span
                        ),
                        span,
                    )
                )
                continue
            if not types_equal(tacc(const, "type"), tacc(field, "type")):
                # The class attribute and the instance field disagree on
                # the type (a re-annotation spells this in CPython, which
                # keeps the class attribute and gives the instance its
                # own). One struct slot cannot hold both, so the fence
                # names the field and the two types.
                self.fail(
                    tget(info, "node"),
                    "PS1003",
                    f"{class_name}.{tacc(field, 'name')} is a {_show(tacc(const, 'type'))} class attribute "
                    f"and a {_show(tacc(field, 'type'))} field",
                )
            seeds.append(
                _setattr_node(_name("self", self_type, span), tacc(field, "name"), tmerge(const, {"span": span}), span)
            )
        if self.prelude:
            # The prelude builds the temps the seeds read (the Optional
            # cell), so it comes first.
            seeds = [*self.prelude, *seeds]
            self.prelude = []
        if not seeds:
            return body
        return [*seeds, *body]

    def _method_ir(
        self,
        name: str,
        params: list[dict[str, Any]],
        ret: dict[str, Any],
        body: list[dict[str, Any]],
        span: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "name": name,
            "params": params,
            "returnType": ret,
            "locals": [{"name": local, "type": typ} for local, typ in self.locals.items()]
            if self.locals
            else [{"name": tacc(param, "name"), "type": tacc(param, "type")} for param in params],
            "body": body,
            "span": span,
        }

    def _cached_slot_type(self, typ: dict[str, Any]) -> bool:
        """True when a value of this type can live in a cached property's slot.

        The slot is a struct field, so it takes the field types the struct
        layout carries: `str`, `int`, `list`, `dict` and the pointer
        classes. A `float`, a `bool` and a tuple have no field form, so the
        cached property keeps its fence.
        """
        kind = _type_kind(typ)
        if kind in {"str", "int", "list", "dict"}:
            return True
        if kind == "class":
            return bool(tget(typ, "name") in PTR_CLASSES)
        return False

    def _cached_accessor(self, node: ast.ClassDef, info: dict[str, Any], name: str) -> dict[str, Any] | None:
        """The accessor method a cached property's read site calls.

        The accessor owns the whole protocol (issue #440): the first read
        calls the getter once, stores the value in the class's hidden slot
        and marks the slot computed; every later read answers the stored
        value. The getter itself stays an ordinary method (`cls.{C}.{name}`),
        so the accessor calls it the way a `@property` read calls its getter.
        """
        sig = tacc(info, "methods").get(name)
        if sig is None:
            return None
        ret = sig[1]
        span = span_of(node, self.filename)
        self_type = _class_type(node.name)
        self_n = _name("self", self_type, span)
        value_slot = f"__cached_{name}"
        flag_slot = f"__cached_{name}_set"
        flag = _attr_node(self_n, flag_slot, _leaf_type("bool"), span)
        value = _attr_node(self_n, value_slot, ret, span)
        owner = tacc(info, "method_owner").get(name, node.name)
        getter = _function_call(f"cls.{owner}.{name}", [self_n], ret, span)
        # The computed value rides a local: the store writes the slot and
        # the return answers the same value, the way CPython's descriptor
        # stores the getter's result and returns it.
        computed = f"__cached_{name}_value"
        params = [_self_param(node.name)]
        saved_locals = dict(self.locals)
        self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
        tset(self.locals, computed, ret)
        try:
            body = [
                _if_node(
                    flag,
                    [_return_node(value, span)],
                    [
                        _assign_node(computed, getter, span),
                        _setattr_node(self_n, value_slot, _name(computed, ret, span), span),
                        _setattr_node(self_n, flag_slot, _const_bool(True, span), span),
                        _return_node(_name(computed, ret, span), span),
                    ],
                    span,
                ),
            ]
            return self._method_ir(f"__cached_{name}", params, ret, body, span)
        finally:
            self.locals = saved_locals

    def _dataclass_post_init(
        self, node: ast.ClassDef, info: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The `__post_init__` call the generated init ends with, or None.

        CPython's `@dataclass` synthesizes an `__init__` that calls
        `self.__post_init__()` when the class (or an ancestor) defines
        one (issue #452). The call is static: the definer's own body
        runs, so the hook reads and writes the instance fields the way
        CPython's does. A class that defines no `__post_init__` anywhere
        in its MRO gets no call.
        """
        owner = self._definer(node.name, "__post_init__")
        if owner is None:
            return None
        emit = self._emit_owner(node.name, "__post_init__")
        sig = tacc(tacc(self.classes[owner], "methods"), "__post_init__")
        if sig[1] is not None and _type_kind(sig[1]) != "none":
            self.fail(node, "PS1003", "__post_init__ returns None")
        self_type = _class_type(node.name)
        return _expr_stmt_node(
            _function_call(f"cls.{emit}.__post_init__", [_name("self", self_type, span)], _leaf_type("none"), span),
            span,
        )

    def _initless_field_store(
        self, node: ast.ClassDef, field: dict[str, Any], span: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """The store a `field(init=False)` field gets in the generated init.

        CPython's `init=False` field with a default is not a constructor
        parameter, but the generated `__init__` still writes the default
        into the instance (issue #452). A factory field calls the factory
        there, so every instance gets its own value. A field with no
        default at all stays unset in CPython (the read raises
        `AttributeError`); the lowered struct always has the slot, so
        that shape fences instead of answering a wrong value.
        """
        self_type = _class_type(node.name)
        target = _name("self", self_type, span)
        if thas(field, "factory"):
            marker = tacc(field, "factory")
            saved_prelude = self.prelude
            self.prelude = []
            try:
                value = self._factory_default(marker, tacc(field, "type"), node)
            finally:
                inner = self.prelude
                self.prelude = saved_prelude
            return [*inner, _setattr_node(target, tacc(field, "name"), value, span)]
        default = tget(field, "default")
        if default is None:
            self.fail(node, "PS2002", "field(init=False) needs a default")
        if tget(field, "optdefault"):
            value = self._opt_box(default, tacc(field, "type"), span)
        else:
            value = default
        return [_setattr_node(target, tacc(field, "name"), value, span)]

    def _generated_method(self, node: ast.ClassDef, info: dict[str, Any]) -> dict[str, Any] | None:
        mode = tget(info, "generated_init")
        if mode is None:
            return None
        params, ret = tacc(tacc(info, "methods"), "__init__")
        span = span_of(node, self.filename)
        self_type = _class_type(node.name)
        self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
        if mode == "dataclass":
            # The dataclass base (issue #452): the base's fields are the
            # instance's leading slots, so the generated init writes them
            # before the child's own, the order the layout declares.
            body: list[dict[str, Any]] = []
            param_names = {tacc(param, "name") for param in params}
            for field in tget(info, "declared_fields", tacc(info, "own_fields")):
                if tacc(field, "name") not in param_names:
                    # A `field(init=False)` field (issue #452): no
                    # parameter exists, so the init writes the default
                    # (the Optional cell for `None`) or calls the factory.
                    body.extend(self._initless_field_store(node, field, span))
                    continue
                body.append(
                    _setattr_node(
                        _name("self", self_type, span),
                        tacc(field, "name"),
                        _name(tacc(field, "name"), tacc(field, "type"), span),
                        span,
                    )
                )
            post = self._dataclass_post_init(node, info, span)
            if post is not None:
                body.append(post)
        elif mode == "const-seed":
            # The seeding init: the class body's constant attributes fill
            # the instance slots before any method writes them (issue
            # #444).
            body = self._seed_const_fields(node.name, info, [], span)
        else:
            parent = tget(info, "init_target") or tget(info, "base")
            args = [_name(tacc(param, "name"), tacc(param, "type"), span) for param in params]
            body = [_expr_stmt_node(_function_call(f"cls.{parent}.__init__", args, _leaf_type("none"), span), span)]
        return self._method_ir("__init__", params, ret, body, span)

    def _generated_repr(self, node: ast.ClassDef, info: dict[str, Any]) -> dict[str, Any] | None:
        """The dataclass `__repr__`: `ClassName(field=..., ...)` as one str.

        CPython's `@dataclass` synthesizes `__repr__` from the field list,
        so `print(P(1))` on a dataclass prints `P(x=1)` (issue #1246). The
        generated body concatenates the class name with each field's
        `name=` and repr (`ps_str_format` for the scalars, the container
        repr rows for list/dict/set); a field whose repr is outside the
        printable set keeps the `print` fence instead of emitting a wrong
        string. A written `__repr__` or `__str__` wins, as in CPython.
        A field spelled `field(repr=False)` (issue #452) drops out of the
        body, the way CPython's `repr` flag drops it.
        """
        mode = tget(info, "generated_init")
        if mode != "dataclass" or not tget(info, "generated_repr"):
            return None
        fields = [
            field for field in tget(info, "declared_fields", tacc(info, "own_fields")) if tget(field, "repr", True)
        ]
        if any(not self._reprable_field(tacc(field, "type")) for field in fields):
            return None
        span = span_of(node, self.filename)
        self_type = _class_type(node.name)
        params = [_self_param(node.name)]
        self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
        parts: list[dict[str, Any]] = [_const_str_node(f"{node.name}(", span)]
        prelude_stmts: list[dict[str, Any]] = []
        for index, field in enumerate(fields):
            if index > 0:
                parts.append(_const_str_node(", ", span))
            parts.append(_const_str_node(f"{tacc(field, 'name')}=", span))
            read = _attr_node(_name("self", self_type, span), tacc(field, "name"), tacc(field, "type"), span)
            saved = self.prelude
            self.prelude = []
            try:
                rendered = self._field_repr(read, tacc(field, "type"), node, span, tacc(field, "name"))
            finally:
                inner = self.prelude
                self.prelude = saved
            if rendered is None:
                return None
            prelude_stmts.extend(inner)
            parts.append(rendered)
        parts.append(_const_str_node(")", span))
        body = [*prelude_stmts, _return_node(_concat_str(parts, span), span)]
        tset(tacc(info, "methods"), "__repr__", (params, _leaf_type("str")))
        tset(tacc(info, "method_kind"), "__repr__", "method")
        tset(tacc(info, "method_owner"), "__repr__", node.name)
        return self._method_ir("__repr__", params, _leaf_type("str"), body, span)

    def _generated_eq(self, node: ast.ClassDef, info: dict[str, Any]) -> dict[str, Any] | None:
        """The dataclass `__eq__`: fieldwise equality, identity if equal.

        CPython's `@dataclass` synthesizes `__eq__` as `other is self or
        self._fields == other._fields` (issue #1279), so `C(1) == C(1)` is
        True where the identity fallback answered False. The generated body
        is the identity compare plus one short-circuiting chain over the
        field pairs; each field compare recurses through `_compare_values`,
        so a container or nested-dataclass field compares by value. A
        written `__eq__` wins, as in CPython; `eq=False` on the decorator
        is a different decorator spelling and never reaches this class
        lowering. A field spelled `field(compare=False)` (issue #452)
        drops out of the chain, the way CPython's `compare` flag drops it.
        """
        if not tget(info, "generated_eq"):
            return None
        fields = [
            field for field in tget(info, "declared_fields", tacc(info, "own_fields")) if tget(field, "compare", True)
        ]
        if any(not self._eq_comparable_field(tacc(field, "type"), current=node.name) for field in fields):
            return None
        span = span_of(node, self.filename)
        self_type = _class_type(node.name)
        params = tacc(tacc(info, "methods"), "__eq__")[0]
        self.locals = {tacc(param, "name"): tacc(param, "type") for param in params}
        self_n = _name("self", self_type, span)
        other_n = _name("other", self_type, span)
        bool_t = _leaf_type("bool")
        res = self._temp("eq")
        tset(self.locals, res, bool_t)
        res_n = _name(res, bool_t, span)
        field_stmts: list[dict[str, Any]] = []
        for field in fields:
            f_self = _attr_node(self_n, tacc(field, "name"), tacc(field, "type"), span)
            f_other = _attr_node(other_n, tacc(field, "name"), tacc(field, "type"), span)
            saved = self.prelude
            self.prelude = []
            try:
                pair = self._compare_values(node, "==", f_self, f_other, span)
            finally:
                inner = self.prelude
                self.prelude = saved
            cond = self._truthy(res_n, span)
            field_stmts.append(_if_node(cond, [*inner, _assign_node(res, pair, span)], [], span))
        body = [
            # `other is self` answers True without reading a field; the
            # chain below runs only for two distinct instances.
            _assign_node(res, _const_bool(True, span), span),
            _if_node(_compare_node("is not", self_n, other_n, span), field_stmts, [], span),
            _return_node(res_n, span),
        ]
        return self._method_ir("__eq__", params, bool_t, body, span)

    def _eq_comparable_field(
        self, typ: dict[str, Any], seen: frozenset[str] | None = None, current: str | None = None
    ) -> bool:
        """Whether a field type has an `==` this lowering can spell.

        The scalars, the containers, and a nested dataclass (whose own
        generated `__eq__` the body calls) are comparable; anything else
        keeps the identity fallback. `current` names the class whose
        `__eq__` is being decided, so a self-referencing field (a tree of
        nodes) stays comparable: the body calls the class's own `__eq__`
        and the recursion ends on the data, not on the types.
        """
        seen = seen or frozenset()
        kind = _type_kind(typ)
        if kind in {"int", "float", "str", "bool", "bytes", "none"}:
            return True
        if kind == "list":
            elem = tget(typ, "elem")
            return elem is not None and self._eq_comparable_field(elem, seen, current)
        if kind == "dict":
            key = tget(typ, "key")
            value = tget(typ, "value")
            return (
                key is not None
                and value is not None
                and self._eq_comparable_field(key, seen, current)
                and self._eq_comparable_field(value, seen, current)
            )
        if kind == "class":
            class_name = str(tacc(typ, "name"))
            if class_name == current:
                return True
            class_info = self.classes.get(class_name)
            if class_info is None:
                # A class the collect pass has not reached yet: it is a
                # forward reference, and its own pass decides whether it
                # gets an `__eq__`.
                return False
            if tget(class_info, "generated_eq"):
                return True
            if tget(class_info, "generated_init") == "dataclass":
                return True
            if tget(tget(class_info, "methods", {}), "__eq__") is not None:
                return tget(tget(class_info, "method_kind", {}), "__eq__") == "method"
            return False
        return False

    def _reprable_field(self, typ: dict[str, Any], seen: frozenset[str] | None = None) -> bool:
        """Whether a field type has a repr this lowering can spell.

        The scalars, the containers whose element type is a scalar, and a
        nested dataclass (whose own `__repr__` the generated body calls)
        are printable; anything else keeps the `print` fence. `seen` holds
        the classes on the way in, so a cyclic class graph stops instead
        of recursing forever.
        """
        seen = seen or frozenset()
        kind = _type_kind(typ)
        if kind in {"int", "float", "str", "bool", "bytes", "none"}:
            return True
        if kind == "list":
            elem = tget(typ, "elem")
            return elem is not None and self._reprable_field(elem, seen)
        if kind == "dict":
            return type_spec(typ, self.classes) is not None
        if kind == "class":
            return self._nested_repr_callable(tacc(typ, "name"), seen)
        return False

    def _nested_repr_callable(self, class_name: str, seen: frozenset[str] = frozenset()) -> bool:
        """Whether a nested class field's own `__repr__` the generated body
        can call: a dataclass with a printable field set, or a class that
        wrote its own `__repr__`."""
        info = self.classes.get(class_name)
        if info is None:
            return False
        if tget(tget(info, "methods", {}), "__repr__") is not None:
            return tget(tget(info, "method_kind", {}), "__repr__") == "method"
        if tget(info, "generated_init") != "dataclass" or class_name in seen:
            return False
        nested = frozenset({*seen, class_name})
        return all(self._reprable_field(tacc(field, "type"), nested) for field in tget(info, "own_fields", []))

    def _tuple_repr_value(
        self, read: dict[str, Any], typ: dict[str, Any], node: ast.AST, span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The repr text of a synthetic fixed tuple, fields in order.

        The record is not a sequence cell, so the sequence repr helper cannot
        read it directly. Spell the small concatenation instead; each field
        then uses the same scalar/container/nested-model repr lowering as a
        dataclass field.
        """
        info = self.classes.get(tacc(typ, "name"), {})
        if not tget(info, "tuple") or tget(info, "namedtuple"):
            return None
        fields = tacc(info, "fields")
        parts: list[dict[str, Any]] = [_const_str_node("(", span)]
        for index, field in enumerate(fields):
            if index:
                parts.append(_const_str_node(", ", span))
            field_type = tacc(field, "type")
            read_field = _ir.attr(str(tacc(field, "name")), _mk_type(field_type), dict_to_node(read), _mk_span(span))
            rendered = self._field_repr(read_field, field_type, node, span)
            if rendered is None:
                return None
            parts.append(rendered)
        if len(fields) == 1:
            parts.append(_const_str_node(",", span))
        parts.append(_const_str_node(")", span))
        return _concat_str(parts, span)

    def _field_repr(
        self, read: dict[str, Any], typ: dict[str, Any], node: ast.AST, span: dict[str, Any], field_name: str = ""
    ) -> dict[str, Any] | None:
        """One field's repr text: the scalars ride `%r`, containers ride the
        `ps_seq_repr`/`ps_map_repr` rows, a nested dataclass rides its own
        `__repr__`, None is the literal `None`."""
        kind = _type_kind(typ)
        if kind == "none":
            return _const_str_node("None", span)
        if kind in {"int", "float", "str", "bool", "bytes"}:
            fmt = _const_str_node("%r", span)
            expr = _call_node(
                {"kind": "module", "module": "builtins", "name": "format"},
                [fmt, read],
                _leaf_type("str"),
                span,
            )
            tset(expr, "symbol", "ps_str_format")
            tset(expr, "format_style", "percent")
            return expr
        if kind == "list":
            elem = tget(typ, "elem")
            if elem is not None and _type_kind(elem) == "class" and not tget(typ, "set") and field_name:
                # A list of models reprs as the elementwise repr join
                # (issue #1895): `[` + the elements' own reprs joined on
                # ", " + `]`, which is exactly CPython's list repr. The
                # comprehension spelling goes through the ordinary
                # expression lowering, so the loop lands in the prelude
                # the caller splices ahead of the return, and `repr` of
                # each element dispatches to the model's own generated
                # or written dunder.
                template = f'"[" + ", ".join([repr(__elem) for __elem in self.{field_name}]) + "]"'
                tree = ast.parse(template, mode="eval").body
                return self._expr(tree)
            spec = type_spec(elem, self.classes) if elem is not None else None
            if spec is None:
                return None
            is_set = _const_int_node(1 if tget(typ, "set") else 0, span)
            expr = _call_node(
                {"kind": "module", "module": "builtins", "name": "seq_repr"},
                [read, _const_str_node(spec, span), is_set],
                _leaf_type("str"),
                span,
            )
            tset(expr, "symbol", "ps_seq_repr")
            return expr
        if kind == "dict":
            spec = type_spec(typ, self.classes)
            if spec is None:
                return None
            expr = _call_node(
                {"kind": "module", "module": "builtins", "name": "map_repr"},
                [read, _const_str_node(spec, span)],
                _leaf_type("str"),
                span,
            )
            tset(expr, "symbol", "ps_map_repr")
            return expr
        if kind == "class":
            tuple_rendered = self._tuple_repr_value(read, typ, node, span)
            if tuple_rendered is not None:
                return tuple_rendered
            if not self._nested_repr_callable(tacc(typ, "name")):
                return None
            return _function_call(f"cls.{tacc(typ, 'name')}.__repr__", [read], _leaf_type("str"), span)
        return None

    def _param_default(self, arg: ast.arg, default_node: ast.expr, param: dict[str, Any]) -> None:
        if tget(tacc(param, "type"), "optional"):
            value = self._expr(default_node)
            if _node_kind(value) != "const":
                self.fail(default_node, "PS2002", "a default must be a constant")
            if _type_kind(tacc(value, "type")) != "none" and not types_equal(
                tacc(value, "type"), tacc(tacc(param, "type"), "elem")
            ):
                self.fail(
                    default_node,
                    "PS1003",
                    f"{arg.arg} is {_show(tacc(value, 'type'))}, not {_show(tacc(param, 'type'))}",
                )
            tset(param, "default", value)
            tset(param, "optdefault", True)
        elif _type_kind(tacc(param, "type")) == "dynval":
            # A dynval-parameter default (issue #1226): the value boxes into
            # the tagged cell, so the default is the box call and not a
            # const. It replays per call site like the tuple default does
            # (a fresh cell per omitted argument, value-identical), so the
            # const rule does not apply.
            value = self._expr(default_node, tacc(param, "type"))
            if _node_kind(value) == "assign":
                self.fail(default_node, "PS2002", "a default must be a constant")
            tset(param, "default", value)
        elif _maybe_type_kind(tacc(param, "type")) == "class" and tget(
            self.classes.get(tacc(tacc(param, "type"), "name"), {}), "tuple"
        ):
            # A fixed-shape tuple default: the elements must each be
            # constants, and the shape must match the annotation. The
            # elements are stored, not a materialized record: every call
            # site that omits the argument materializes its own copy
            # (CPython shares one tuple; ours replays — value-identical
            # for the immutable shapes the subset allows).
            fields = tacc(self.classes[tacc(tacc(param, "type"), "name")], "fields")
            if not isinstance(default_node, ast.Tuple) or len(default_node.elts) != len(fields):
                self.fail(default_node, "PS2002", "a tuple default must match the annotation's shape")
            elems = []
            for elt, field in zip(default_node.elts, fields, strict=True):
                value = self._expr(elt, tacc(field, "type"))
                self._expect(elt, tacc(value, "type"), tacc(field, "type"), arg.arg)
                if _node_kind(value) != "const":
                    self.fail(elt, "PS2002", "a tuple default element must be a constant")
                elems.append(value)
            tset(param, "default", _tuple_default(elems, tacc(param, "type")))
        else:
            value = self._expr(default_node, tacc(param, "type"))
            self._expect(default_node, tacc(value, "type"), tacc(param, "type"), arg.arg)
            if _node_kind(value) != "const":
                self.fail(default_node, "PS2002", "a default must be a constant")
            tset(param, "default", value)

    def _missing_contract(self, class_name: str) -> str | None:
        """The first unresolved abstract/Protocol contract of `class_name`.

        The scan walks the MRO from nearest to farthest. A concrete method
        settles its name before an older declaration can mark it abstract;
        a declaration-only row or a method still marked `@abstractmethod`
        marks it abstract until a nearer concrete row settles it. This keeps
        both CPython shapes honest: an abstract method may carry a body, and
        a nearer class may re-abstract an inherited concrete method.
        """
        info = self.classes.get(class_name)
        if info is None or (not tget(info, "protocol") and not tget(info, "abstract_capable")):
            return None
        resolved: set[str] = set()
        for ancestor in tget(info, "mro", [class_name]):
            ainfo = self.classes.get(ancestor, {})
            direct_abstract = set(tget(ainfo, "abstract_methods", [])) | set(tget(ainfo, "contract_methods", {}))
            for method in sorted(direct_abstract - resolved):
                return f"{ancestor}.{method}"
            for method, owner in tget(ainfo, "method_owner", {}).items():
                if method not in resolved and owner == ancestor:
                    resolved.add(method)
        return None

    def _construct(self, node: ast.Call, span: dict[str, Any], name: str) -> dict[str, Any]:
        info = self.classes[name]
        if tget(info, "protocol"):
            self.fail(node, "PS2001", f"cannot instantiate protocol {name}")
        missing_contract = self._missing_contract(name)
        if missing_contract is not None:
            self.fail(
                node,
                "PS2001",
                f"cannot instantiate {name}: {missing_contract} remains abstract",
            )
        if tget(info, "namedtuple"):
            return self._construct_namedtuple(node, span, name, info)
        init = tget(tacc(info, "methods"), "__init__")
        if tget(info, "typevars"):
            return self._construct_generic(node, span, name, init)
        if init is None:
            if node.args or node.keywords:
                self.fail(node, "PS2003", f"{name} takes no arguments")
            return _class_call(name, [], _class_type(name), span)
        params = [param for param in init[0] if tacc(param, "name") != "self"]
        args = self._fill_args(node, params, name)
        if args is None:
            # A generator frame crossed into an iterator-shaped constructor
            # parameter: the frame-specialized copy machinery covers plain
            # function and method calls (#441); the constructor shape fences
            # instead of crashing on the unfilled argument list.
            self.fail(node, "PS2002", f"a generator frame as {name} constructor argument is not lowered")
        return _class_call(name, args, _class_type(name), span)

    def _construct_generic(
        self, node: ast.Call, span: dict[str, Any], name: str, init: tuple[Any, Any] | None
    ) -> dict[str, Any]:
        """`Box(3)` on a `class Box(Generic[T])`: unify the arguments with the
        __init__ parameters to bind its TypeVars, then emit the call against
        the specialized `Box_int`-style class record."""
        if init is None:
            self.fail(node, "PS1003", f"cannot infer type arguments for {name}")
        params = [param for param in init[0] if tacc(param, "name") != "self"]
        mapping: dict[str, dict[str, Any]] = {}
        args = self._fill_generic_args(node, params, mapping, name)
        tvars = tget(self.classes[name], "typevars") or []
        for param in params:
            for tv in _sig_typevars([tacc(param, "type")]):
                if tv not in mapping:
                    bound = self._typevar_bound(tv, node)
                    if bound is None:
                        self.fail(node, "PS1003", f"cannot infer {tv} for {name}")
                    tset(mapping, tv, bound)
        missing = [tv for tv in tvars if tv not in mapping]
        if missing:
            self.fail(node, "PS1003", f"cannot infer {missing[0]} for {name}")
        inst = self._instantiate_class(name, [mapping[tv] for tv in tvars], node)
        for arg, param in zip(args, params, strict=True):
            want = self._subst(tacc(param, "type"), mapping, node)
            if not _has_typevar(want):
                self._expect(node, tacc(arg, "type"), want, name)
        return _class_call(inst, args, _class_type(inst), span)

    def _namedtuple_call(self, node: ast.expr) -> ast.Call | None:
        """The `collections.namedtuple(...)` call, spelled either binding or `collections.namedtuple`."""
        if not isinstance(node, ast.Call):
            return None
        if isinstance(node.func, ast.Name):
            binding = self.bindings.get(node.func.id)
            if binding is not None and binding.module == "collections" and binding.attr == "namedtuple":
                return node
            return None
        if isinstance(node.func, ast.Attribute):
            resolved = self._resolve_module(node.func)
            if resolved is not None and resolved[1] == "collections" and resolved[2] == "namedtuple":
                return node
        return None

    def _namedtuple_decl(self, target: str, call: ast.Call, stmt: ast.stmt) -> None:
        """`P = namedtuple('P', 'x y')` declares the synthetic tuple class `P`.

        Subset: the typename is a str constant, the field names come from a
        str constant split on commas and whitespace or a list/tuple of str
        constants, and `fields=` may name the second argument. `rename`,
        `defaults`, and `module` stay fenced. Field types are fixed by the
        first `P(...)` construction.
        """
        fields_node = call.args[1] if len(call.args) == 2 else None
        for kw in call.keywords:
            if kw.arg == "fields" and fields_node is None:
                fields_node = kw.value
            else:
                self.fail(kw.value, "PS2003", f"namedtuple keyword {kw.arg} is not lowered")
        if len(call.args) not in {1, 2} or fields_node is None:
            self.fail(call, "PS2003", "namedtuple expects a typename and field names")
        type_node = call.args[0]
        if _plain_const_kind(type_node) != "str" or not type_node.value.isidentifier():
            self.fail(call, "PS2003", "namedtuple needs a str typename that is an identifier")
        names = _nt_fields(fields_node)
        if names is None:
            self.fail(call, "PS2003", "namedtuple field names are str constants")
        if len(set(names)) != len(names):
            self.fail(call, "PS2003", "namedtuple field names repeat")
        for field in names:
            if not field.isidentifier() or field.startswith("_"):
                self.fail(call, "PS2003", f"namedtuple field {field} is not an allowed name")
        if target in self.declared or target in self.bindings or target in self.locals:
            self.fail(stmt, "PS2002", f"{target} is already bound")
        typename = type_node.value
        existing = self.classes.get(typename)
        if existing is not None:
            if not tget(existing, "namedtuple") or tacc(existing, "nt_fields") != names:
                self.fail(stmt, "PS2002", f"{typename} is already bound")
        elif typename in self.declared:
            self.fail(stmt, "PS2002", f"{typename} is already bound")
        else:
            tset(
                self.classes,
                typename,
                {
                    "fields": [],
                    "methods": {},
                    "synthetic": True,
                    "tuple": True,
                    "namedtuple": True,
                    "nt_fields": names,
                },
            )
            self.declared.add(typename)
        tset(self.class_aliases, target, typename)
        self.declared.add(target)

    def _collect_namedtuple_class(self, node: ast.ClassDef) -> None:
        """`class P(NamedTuple):` declares the synthetic tuple class `P`.

        The class body is the field declaration: each `name: T` is a
        positional field of that type, and `name: T = v` gives it a default.
        Unlike `collections.namedtuple`, whose field types the first
        construction fixes, the annotations here are the field types.

        Subset: a docstring is allowed; methods, class constants and every
        other class-body statement fence.
        """
        if node.name in self.declared or node.name in self.bindings or node.name in self.sigs:
            self.fail(node, "PS2002", f"{node.name} is already bound")
        names: list[str] = []
        fields: list[dict[str, Any]] = []
        seen_default = False
        for stmt in node.body:
            if _is_docstring(stmt) or isinstance(stmt, ast.Pass):
                continue
            if not (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)):
                self.fail(stmt, "PS1204", f"{type(stmt).__name__} in a NamedTuple body is not lowered")
            name = stmt.target.id
            if name in names:
                self.fail(stmt, "PS2002", f"duplicate field {name}")
            if not name.isidentifier() or name.startswith("_"):
                self.fail(stmt, "PS2003", f"NamedTuple field {name} is not an allowed name")
            typ = self._annotation(stmt.annotation)
            if _type_kind(typ) == "bool":
                self.fail(stmt, "PS2002", "bool fields are not lowered")
            if _type_kind(typ) == "func":
                self.fail(stmt, "PS2002", "callable fields are not lowered")
            field: dict[str, Any] = {"name": name, "type": typ}
            if stmt.value is not None:
                saved_prelude = self.prelude
                self.prelude = []
                try:
                    default = self._expr(stmt.value, None if tget(typ, "optional") else typ)
                finally:
                    self.prelude = saved_prelude
                if _node_kind(default) != "const":
                    self.fail(stmt, "PS2002", "a NamedTuple default must be a constant")
                if tget(typ, "optional"):
                    if _type_kind(tacc(default, "type")) != "none" and not types_equal(
                        tacc(default, "type"), tacc(typ, "elem")
                    ):
                        self.fail(stmt, "PS1003", f"{name} default is not {_show(typ)}")
                    tset(field, "optdefault", True)
                else:
                    self._expect(stmt, tacc(default, "type"), typ, name)
                tset(field, "default", default)
                seen_default = True
            elif seen_default:
                self.fail(stmt, "PS2002", "a non-default field follows a default")
            names.append(name)
            fields.append(field)
        if not names:
            self.fail(node, "PS2003", "a NamedTuple class declares at least one field")
        self.declared.add(node.name)
        self.classes[node.name] = {
            "fields": fields,
            "own_fields": list(fields),
            "constants": {},
            "methods": {},
            "method_kind": {},
            "method_owner": {},
            "synthetic": True,
            "tuple": True,
            "namedtuple": True,
            "nt_fields": names,
            "nt_defaults": {tacc(field, "name"): tacc(field, "default") for field in fields if thas(field, "default")},
        }

    def _construct_namedtuple(
        self, node: ast.Call, span: dict[str, Any], name: str, info: dict[str, Any]
    ) -> dict[str, Any]:
        """`P(1, 2)` or `P(x=1, y=2)`: materialize with per-field setattrs.

        Positional arguments fill fields in order; keywords must name fields
        not already filled. The first construction fixes the field types;
        later ones check against them, like a class without an `__init__`.
        """
        fields = tacc(info, "nt_fields")
        declared = {tacc(field, "name"): tacc(field, "type") for field in tacc(info, "fields")}
        node.args = self._expand_starred(node)
        if len(node.args) > len(fields):
            self.fail(node, "PS2003", f"{name}() expects {len(fields)} argument(s)")
        values: dict[str, dict[str, Any]] = {}
        for field, arg in zip(fields, node.args, strict=False):
            # The field annotation is the expectation (the class body fixes
            # the types), so a `T | None` field accepts a bare T or None and
            # the argument boxes into the optional like any parameter.
            tset(values, field, self._expr(arg, declared.get(field)))
        for kw in node.keywords:
            if kw.arg is None or kw.arg not in fields:
                self.fail(node, "PS2003", f"{name}() keyword arguments name its fields")
            if kw.arg in values:
                self.fail(node, "PS2003", f"{name}() field {kw.arg} is given twice")
            values[kw.arg] = self._expr(kw.value, declared.get(kw.arg))
        defaults = tget(info, "nt_defaults") or {}
        missing = [field for field in fields if field not in values and field not in defaults]
        if missing:
            self.fail(node, "PS2003", f"{name}() is missing field {missing[0]}")
        args = [values[field] if field in values else copy.deepcopy(defaults[field]) for field in fields]
        if not tacc(info, "fields"):
            built: list[dict[str, Any]] = []
            for field, arg in zip(fields, args, strict=True):
                if _type_kind(tacc(arg, "type")) in {"func", "none"}:
                    self.fail(node, "PS2002", f"{name}() field {field} is {_show(tacc(arg, 'type'))}")
                built.append({"name": field, "type": tacc(arg, "type")})
            tacc(info, "fields").extend(built)
        else:
            if len(tacc(info, "fields")) != len(args):
                self.fail(node, "PS2003", f"{name}() expects {len(tacc(info, 'fields'))} argument(s)")
            for field, arg in zip(tacc(info, "fields"), args, strict=True):
                self._expect(node, tacc(arg, "type"), tacc(field, "type"), f"{name}.{tacc(field, 'name')}")
        typ = _class_type(name)
        dest = self._temp("nt").replace(".", "_")
        tset(self.locals, dest, typ)
        made = _class_call(name, [], typ, span)
        self.prelude.append(_assign(dest, made, span))
        for field, arg in zip(fields, args, strict=True):
            self.prelude.append(_setattr_node(_name(dest, typ, span), field, arg, span))
        return _name(dest, typ, span)

    def _typevar_call(self, node: ast.expr) -> ast.Call | None:
        """The `TypeVar('T', ...)` call, spelled through a `from typing import
        TypeVar` local or an erased `typing.TypeVar` attribute."""
        if not isinstance(node, ast.Call):
            return None
        func = node.func
        if isinstance(func, ast.Name):
            if self.type_aliases.get(func.id) == "TypeVar":
                return node
            return None
        if isinstance(func, ast.Attribute):
            resolved = self._resolve_module(func)
            if resolved is not None and resolved[3] == "erased" and resolved[2] == "TypeVar":
                return node
        return None

    def _declare_typevar(self, target: str, call: ast.Call, stmt: ast.AST) -> None:
        """`T = TypeVar('T')` registers `T` as a TypeVar and lowers as a no-op.

        `bound=` records a bound type its annotations erase to directly;
        variance flags are ignored; an unbound TypeVar annotates as a
        `{"kind": "typevar"}` placeholder that only call-site
        monomorphization resolves."""
        if target in self.bindings or target in self.declared or target in self.constants or target in self.typevars:
            self.fail(stmt, "PS2002", f"{target} is already bound")
        if not call.args or _plain_const_kind(call.args[0]) != "str":
            self.fail(call, "PS2003", "TypeVar needs a str name")
        # The bound resolves lazily (issue #412): a `bound=P` spelling may
        # name a class the module declares below the TypeVar, so holding the
        # annotation node and lowering it on first read lets the class
        # collection that runs before the signature pass fill the table.
        bound_node: ast.expr | None = None
        for kw in call.keywords:
            if kw.arg == "bound":
                bound_node = kw.value
            elif kw.arg in {"covariant", "contravariant", "infer_variance"}:
                continue
            else:
                self.fail(kw.value, "PS2003", f"TypeVar keyword {kw.arg} is not lowered")
        tset(self.typevars, target, None)
        tset(self.typevar_bounds, target, bound_node)
        self.declared.add(target)

    def _typevar_bound(self, tv: str, node: ast.AST) -> dict[str, Any] | None:
        """The bound type of `tv`, resolved once per module pass.

        The first read lowers the stored annotation node (a class named
        after the TypeVar resolves then); the resolved type is cached on
        `typevars[tv]`, the shape every reader already consults."""
        bound = self.typevars.get(tv)
        if bound is not None:
            return bound
        bound_node = self.typevar_bounds.get(tv)
        if bound_node is None:
            return None
        typ = self._annotation(bound_node)
        bound = typ if _type_kind(typ) != "typevar" else None
        tset(self.typevars, tv, bound)
        return bound

    def _newtype_call(self, node: ast.expr) -> ast.Call | None:
        """The `NewType('X', base)` call, spelled through a `from typing
        import NewType` local or an erased `typing.NewType` attribute."""
        if not isinstance(node, ast.Call):
            return None
        func = node.func
        if isinstance(func, ast.Name):
            if self.type_aliases.get(func.id) == "NewType":
                return node
            return None
        if isinstance(func, ast.Attribute):
            resolved = self._resolve_module(func)
            if resolved is not None and resolved[3] == "erased" and resolved[2] == "NewType":
                return node
        return None

    def _declare_newtype(self, target: str, call: ast.Call, stmt: ast.AST) -> None:
        """`UserId = NewType("UserId", int)` registers a phantom type.

        The statement lowers as a no-op: the constructor is a compile-time
        retyping with no runtime object behind it, which is the zero-cost
        half of what CPython's identity function does. The base resolves
        eagerly because CPython evaluates the argument at the binding line,
        so every runtime-valid ordering is also the compile-time ordering.
        The subset carries scalar bases and NewType chains; a compound or
        class base keeps the honest fence because container covariance and
        object identity through a retyping are not free.
        """
        if target in self.bindings or target in self.declared or target in self.constants or target in self.typevars:
            self.fail(stmt, "PS2002", f"{target} is already bound")
        if len(call.args) != 2 or call.keywords:
            self.fail(call, "PS2003", "NewType needs a str name and a base type")
        if _plain_const_kind(call.args[0]) != "str":
            self.fail(call, "PS2003", "NewType needs a str name")
        if not isinstance(call.args[0], ast.Constant) or call.args[0].value != target:
            self.fail(call, "PS2002", f"NewType name does not match the binding {target}")
        base = self._newtype_base(call.args[1], call)
        tset(self.newtypes, target, base)
        self.declared.add(target)

    def _newtype_base(self, node: ast.expr, stmt: ast.AST) -> dict[str, Any]:
        """The base type node of one NewType declaration."""
        if isinstance(node, ast.Name):
            if node.id in {"int", "str", "float", "bool", "bytes"}:
                return {"kind": node.id}
            if node.id in self.newtypes:
                # A chained NewType's constructor input is the base phantom
                # itself, so the table entry carries the base's marker and
                # the chain walks through the registrations.
                return self._phantom_type(node.id)
        self.fail(stmt, "PS2002", "a NewType base is a scalar type or another NewType in the subset")
        raise AssertionError("unreachable")

    def _phantom_type(self, name: str) -> dict[str, Any]:
        """The type node an annotation naming the phantom `name` carries."""
        typ = copy.deepcopy(self.newtypes[name])
        tset(typ, "phantom", name)
        return typ

    def _phantom_decay(self, typ: dict[str, Any]) -> dict[str, Any]:
        """`typ` with every phantom marker walked off through the chain.

        `AdminId = NewType("AdminId", UserId)` over `UserId` over `int`
        decays to the plain int node: the representation the value actually
        carries. A marker whose registration is missing (a cross-module
        boundary the subset does not carry) decays to the node itself.
        """
        cur = typ
        seen: set[str] = set()
        while tget(cur, "phantom") and tget(cur, "phantom") not in seen:
            seen.add(tacc(cur, "phantom"))
            base = self.newtypes.get(tacc(cur, "phantom"))
            if base is None:
                break
            cur = base
        return copy.deepcopy(cur)

    def _accepts_phantom(self, want: dict[str, Any], got: dict[str, Any]) -> bool:
        """Whether the phantom-typed `got` substitutes for `want`.

        The chain rule is the static NewType rule: a phantom value is a
        subtype of every type its chain walks through, so an `AdminId`
        fills a `UserId` or an `int` slot, while only an exact `UserId`
        fills the `UserId` constructor-free positions. The reverse never
        holds: a plain int is not a `UserId` until the constructor proves it.
        """
        got_mark = tget(got, "phantom")
        if not got_mark or not isinstance(got_mark, str):
            return False
        want_mark = tget(want, "phantom")
        if want_mark:
            cur: dict[str, Any] | None = got
            seen: set[str] = set()
            while cur is not None and tget(cur, "phantom") and tget(cur, "phantom") not in seen:
                if tget(cur, "phantom") == want_mark:
                    return True
                seen.add(tacc(cur, "phantom"))
                cur = self.newtypes.get(tacc(cur, "phantom"))
            return False
        return types_equal(want, self._phantom_decay(got))

    def _is_generic_name(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            return self.type_aliases.get(node.id) == "Generic"
        if isinstance(node, ast.Attribute):
            resolved = self._resolve_module(node)
            return resolved is not None and resolved[3] == "erased" and resolved[2] == "Generic"
        return False

    def _generic_base(self, node: ast.expr) -> list[str] | None:
        """A `Generic[T, ...]` (or bare `Generic`) base: the declared TypeVar
        names it parameterizes over, or None when this is not a Generic base."""
        if isinstance(node, ast.Subscript):
            if not self._is_generic_name(node.value):
                return None
            elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            return [elt.id for elt in elts if isinstance(elt, ast.Name) and elt.id in self.typevars]
        if self._is_generic_name(node):
            return []
        return None

    def _instantiate_class(self, base: str, arg_types: list[dict[str, Any]], node: ast.AST) -> str:
        """Register (or reuse) `base` specialized at `arg_types` and return the
        emitted class name; the specialized record is queued to lower."""
        info = self.classes[base]
        tvars = tget(info, "typevars") or []
        if len(arg_types) != len(tvars):
            self.fail(node, "PS1003", f"{base} takes {len(tvars)} type argument(s)")
        mapping: dict[str, dict[str, Any]] = {}
        for tv, typ in zip(tvars, arg_types, strict=True):
            if _type_kind(typ) == "none":
                self.fail(node, "PS1003", f"cannot instantiate {base} with none")
            bound = self._typevar_bound(tv, node)
            if bound is not None and not types_equal(typ, bound):
                self.fail(node, "PS1003", f"{_show(typ)} is outside the bound {_show(bound)} of {tv}")
            tset(mapping, tv, typ)
        key = (base, tuple(type_key(typ) for typ in arg_types))
        name = self.class_insts.get(key)
        if name is not None:
            return name
        name = f"{base}_{'_'.join(_type_slug(typ) for typ in arg_types)}"
        if name in self.classes or name in self.declared:
            self.fail(node, "PS2002", f"{name} is already bound")
        inst = copy.deepcopy(info)
        tset(
            inst,
            "fields",
            [
                tmerge(field, {"type": self._subst(tacc(field, "type"), mapping, node)})
                for field in tacc(inst, "fields")
            ],
        )
        tset(
            inst,
            "own_fields",
            [
                tmerge(field, {"type": self._subst(tacc(field, "type"), mapping, node)})
                for field in tget(inst, "own_fields", [])
            ],
        )
        tset(
            inst,
            "declared_fields",
            [
                tmerge(field, {"type": self._subst(tacc(field, "type"), mapping, node)})
                for field in tget(inst, "declared_fields", tacc(inst, "own_fields"))
            ],
        )
        for field in tacc(inst, "fields") + tacc(inst, "own_fields") + tacc(inst, "declared_fields"):
            default = tget(field, "default")
            if default is not None:
                tset(default, "type", self._subst(tacc(default, "type"), mapping, node))
        tset(
            inst,
            "methods",
            {
                mname: (
                    [tmerge(param, {"type": self._subst(tacc(param, "type"), mapping, node)}) for param in params],
                    self._subst(ret, mapping, node),
                )
                for mname, (params, ret) in tacc(inst, "methods").items()
            },
        )
        tset(
            inst,
            "method_owner",
            {mname: (name if owner == base else owner) for mname, owner in tacc(inst, "method_owner").items()},
        )
        inst.pop("typevars", None)
        tset(inst, "instance_of", base)
        # The specialization is the generic base's own layout with concrete
        # types substituted, not a fresh subclass that prepends fields. Its
        # method-resolution order therefore keeps the base's ancestors, and
        # every class on the base's layout spine is on the specialization's
        # spine too. Dropping them here made an inherited method look like
        # an off-spine owner that had to be re-lowered; across module
        # boundaries that owner node is unavailable and the drain crashed.
        tset(inst, "mro", [name, *tget(info, "mro", [base])])
        tset(inst, "chain", {name, *tget(info, "chain", {base})})
        tset(self.classes, name, inst)
        self.declared.add(name)
        self.known_classes.add(name)
        tset(self.class_insts, key, name)
        base_node = tget(info, "node")
        if base_node is not None:
            self.class_queue.append((base_node, name, mapping))
        return name

    def _user_dunder_binary(
        self, node: ast.BinOp, dunder: str, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """`a + b` on a user class dispatches to its `__add__` (and the rest of
        the arithmetic dunders likewise) exactly like the explicit call
        `a.__add__(b)` would: statically, to the owner's body.

        The dispatch is deliberately narrower than CPython's: the operand must
        type-match the parameter's annotation, or the operator keeps its fence.
        CPython would try the reflected `__radd__` next; the subset does not
        dispatch reflected operators yet, so a mismatched operand fences rather
        than silently computing the wrong arm. Synthetic stdlib classes never
        enter here - their arithmetic is the hardcoded table above."""
        left_name = tget(tacc(left, "type"), "name")
        info = self.classes.get(left_name or "")
        if info is None or tget(info, "synthetic"):
            return None
        sig = tget(info, "methods", {}).get(dunder)
        kind = tget(info, "method_kind", {}).get(dunder, "method")
        if sig is None or kind != "method":
            return None
        params = [param for param in sig[0] if tacc(param, "name") != "self"]
        if len(params) != 1:
            return None
        if not types_equal(tacc(params[0], "type"), tacc(right, "type")):
            return None
        entries, mismatch = self._virtual_dispatch_entries(left_name, dunder, sig)
        if mismatch is not None:
            self.fail(
                node,
                "PS2001",
                f"{left_name}.{dunder} has a closed-world override on {mismatch} with a different signature",
            )
        if entries:
            return self._virtual_dispatch_prepared(span, left, left_name, dunder, sig, entries, [right])
        owner = self._emit_owner(left_name, dunder)
        return _function_call(f"cls.{owner}.{dunder}", [left, right], sig[1], span)

    def _user_dunder_reflected(
        self, node: ast.BinOp, rdunder: str, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """`a + b` where `a` carries no matching dunder tries `b`'s reflected
        `__radd__` next, exactly like CPython's second arm: closed-world on
        the exact runtime layout, with `b` as self and `a` as the parameter.

        The narrowing matches the forward dispatch: the operand must type-match
        the annotation or the operator keeps its fence. CPython's subclass
        precedence (a reflected arm on a subclass of the left type goes first)
        cannot appear statically here - the forward arm only wins when it
        type-matched, which is the same order CPython resolves for unrelated
        types."""
        right_name = tget(tacc(right, "type"), "name")
        info = self.classes.get(right_name or "")
        if info is None or tget(info, "synthetic"):
            return None
        sig = tget(info, "methods", {}).get(rdunder)
        kind = tget(info, "method_kind", {}).get(rdunder, "method")
        if sig is None or kind != "method":
            return None
        params = [param for param in sig[0] if tacc(param, "name") != "self"]
        if len(params) != 1:
            return None
        if not types_equal(tacc(params[0], "type"), tacc(left, "type")):
            return None
        entries, mismatch = self._virtual_dispatch_entries(right_name, rdunder, sig)
        if mismatch is not None:
            self.fail(
                node,
                "PS2001",
                f"{right_name}.{rdunder} has a closed-world override on {mismatch} with a different signature",
            )
        if entries:
            return self._virtual_dispatch_prepared(span, right, right_name, rdunder, sig, entries, [left])
        owner = self._emit_owner(right_name, rdunder)
        return _function_call(f"cls.{owner}.{rdunder}", [right, left], sig[1], span)

    def _class_binary(
        self, node: ast.BinOp, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any]:
        op = type(node.op)
        left_name = tget(tacc(left, "type"), "name")
        right_name = tget(tacc(right, "type"), "name")
        if tget(tacc(left, "type"), "handle") or tget(tacc(right, "type"), "handle"):
            # An opaque handle is a bare pointer at the ABI: arithmetic on it
            # would be pointer arithmetic on a foreign object (issue #224).
            self.fail(
                node,
                "PS4016",
                f"{op.__name__} on the ffi handle {left_name if tget(tacc(left, 'type'), 'handle') else right_name} "
                "is not lowered; a handle is an opaque token",
            )
        if op in {ast.Add, ast.Sub}:
            sign = "+" if op is ast.Add else "-"
            if left_name in {"Date", "DateTime"} and right_name == "TimeDelta":
                return _binary_node(sign, left, right, tacc(left, "type"), span)
            if left_name == "TimeDelta" and right_name == "TimeDelta":
                return _binary_node(sign, left, right, tacc(left, "type"), span)
            if op is ast.Sub and left_name == right_name and left_name in {"Date", "DateTime"}:
                return _binary_node("-", left, right, _class_type("TimeDelta"), span)
        dunder = _DUNDER_BINARY.get(op)
        if dunder is not None:
            dispatched = self._user_dunder_binary(node, dunder, left, right, span)
            if dispatched is not None:
                return dispatched
            rdunder = _DUNDER_REFLECTED.get(op)
            if rdunder is not None:
                # CPython's second arm: `a + b` with no matching forward dunder
                # asks `b.__radd__(a)` before giving up.
                reflected = self._user_dunder_reflected(node, rdunder, left, right, span)
                if reflected is not None:
                    return reflected
        if op is ast.Div:
            # `p / x` is pathlib's __truediv__/__rtruediv__: joinpath each way.
            if left_name == "Path" and _type_kind(tacc(right, "type")) == "str":
                return self._abi_call(
                    "pathlib", "Path.__truediv__", [left, right], tacc(left, "type"), "ps_path_joinpath", span
                )
            if left_name == "Path" and right_name == "Path":
                return self._abi_call(
                    "pathlib", "Path.__truediv__", [left, right], tacc(left, "type"), "ps_path_joinpath_p", span
                )
            if _type_kind(tacc(left, "type")) == "str" and right_name == "Path":
                return self._abi_call(
                    "pathlib", "Path.__rtruediv__", [left, right], tacc(right, "type"), "ps_path_rjoin", span
                )
        self.fail(node, "PS2004", f"{op.__name__} on {left_name} and {right_name} is not lowered")
        raise AssertionError("unreachable")

    def _ndarray_attr(self, obj: dict[str, Any], name: str, span: dict[str, Any], node: ast.AST) -> dict[str, Any]:
        """The ndarray attribute surface (issue #496): the metadata reads
        call the runtime, and any other name fences by name."""
        if name == "ndim":
            return self._abi_call("pyscriptc_ndarray", "ndim", [obj], {"kind": "int"}, "ps_nd_ndim", span)
        if name == "size":
            return self._abi_call("pyscriptc_ndarray", "size", [obj], {"kind": "int"}, "ps_nd_size", span)
        if name == "nbytes":
            return self._abi_call("pyscriptc_ndarray", "nbytes", [obj], {"kind": "int"}, "ps_nd_nbytes", span)
        if name == "dtype":
            # The dtype is static: it rides on the array's IR type, so the
            # attribute constructs the dtype object of the compile-time-known
            # name, not a runtime read. numpy spells the dtype as an object;
            # the object's `str` is the name, so the duck-typing spellings
            # (`str(arr.dtype)`, printing it, comparing against the name)
            # keep working (issue #496's T3).
            from pyscriptc.restlower._ndarray import _nddtype_construct  # noqa: PLC0415  # local import avoids the cycle

            return _nddtype_construct(self, _nd_dtype_of(tacc(obj, "type")), span)
        if name == "shape":
            return self._abi_call(
                "pyscriptc_ndarray", "shape", [obj], {"kind": "list", "elem": {"kind": "int"}}, "ps_nd_shape", span
            )
        self.fail(
            node,
            "PS2001",
            f"pyscriptc_ndarray.{name} is not in the lowered subset of pyscriptc_ndarray",
        )
        raise AssertionError("unreachable")

    def _http_handler_attr(
        self, node: ast.AST, obj: dict[str, Any], name: str, span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The handler instance's request-backed attribute, or None.

        `self.path` reads the request's target, `self.headers` the parsed
        header block, `self.rfile` the request's body reader and
        `self.wfile` the response's body writer (issue #1270, slice 2).
        Each one is a runtime call over the `_request` or `_response`
        record the accept loop parked on the instance, so a read lowers
        here and never lands in the field table.

        The handler's `self` is an ordinary class instance, so a plain
        name never reaches this: only the four request-backed attributes
        route through.
        """
        from pyscriptc.restlower._httpserver import handler_attr

        if not self.is_http_handler_instance(tget(tacc(obj, "type"), "name")):
            return None
        return handler_attr(self, node, span, obj)

    def _lookup_attr(
        self,
        obj: dict[str, Any],
        name: str,
        span: dict[str, Any],
        node: ast.AST,
        expect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if _type_kind(tacc(obj, "type")) == "exc":
            if name == "args":
                return self._abi_call("builtins", "exc.args", [obj], _list_type(_leaf_type("str")), "ps_exc_args", span)
            if name == "exceptions":
                # A group's sub-exceptions: the runtime copies the payload
                # slots back into a fresh list of the same records, so the
                # items keep their identity and the list is the caller's own.
                # A non-group receiver raises AttributeError at runtime, the
                # same answer CPython gives.
                exc_list = {"kind": "list", "elem": {"kind": "exc"}}
                return self._abi_call("builtins", "exc.exceptions", [obj], exc_list, "ps_exc_group_items", span)
            bound = tget(tacc(obj, "type"), "name")
            if bound:
                # `except C as e` over a user exception class (issue #448):
                # the runtime record carries the class instance as its
                # payload, so the custom fields read through it. The read is
                # a normal attribute read on the payload pointer: the emitter
                # knows the class layout statically, so the field keeps its
                # own type. Methods and the builtin attributes stay fenced:
                # the payload is the record the raise site built, nothing
                # else.
                target = self.class_aliases.get(bound, bound)
                info = self.classes.get(target)
                if info is not None:
                    for field in tacc(info, "fields"):
                        if tacc(field, "name") == name:
                            return _attr_node(obj, name, tacc(field, "type"), span)
                    # A class-body constant the class declares (`tag: str =
                    # "sub"`): CPython's instance read falls back to the
                    # class attribute (issue #444's rule), and the payload
                    # is that class's instance, so the constant reads
                    # through it the same way an ordinary instance read
                    # does.
                    const = self._class_const(target, name)
                    if const is not None:
                        return tmerge(const, {"span": span})
            self.fail(node, "PS2001", f"exception has no attribute {name}")
        if tget(obj, "symbol") == "ps_exc_class" and tget(obj, "attrtype") == "type":
            # type(e): the carrier holds the runtime class name. `.__name__`
            # is that name; any other attribute is not in the subset.
            if name == "__name__":
                return obj
            self.fail(node, "PS2001", f"type(e) has no attribute {name}")
        if _type_kind(tacc(obj, "type")) != "class":
            # A lowered uuid call keeps the `.hex` attribute CPython's UUID
            # holds: the canonical text without the dashes.
            hexed = uuid_hex_attr(self, obj, name, span)
            if hexed is not None:
                return hexed
            if name == "value" and _type_kind(tacc(obj, "type")) in ("int", "str"):
                # An enum member read through a variable: IntEnum and
                # StrEnum erase their members to the plain value types, so
                # the slot already holds what CPython's `.value` answers
                # and the read is the receiver unchanged. The erasure
                # cannot tell a genuine int from an IntEnum member
                # statically, but in valid CPython `.value` is only ever
                # written on a member, so the identity answer is exact for
                # every program the oracle accepts. `.name` stays fenced:
                # the erased slot carries no reverse mapping.
                return obj
            note = annotation_note(name)
            if note is not None:
                self.fail(node, "PS2001", note)
            self.fail(node, "PS2001", f"attribute access is not lowered ({name})")
        class_name = tacc(tacc(obj, "type"), "name")
        # boxed:begin
        if tget(tacc(obj, "type"), "island"):
            return self._island_getattr(obj, name, span, node, expect)
        # boxed:end
        if tget(tacc(obj, "type"), "handle"):
            # An opaque handle has no fields: it is a bare pointer at the
            # ABI, and reading a field would be a wild access (issue #224).
            # A manifest may declare read-only getters for a handle
            # (issue #1343): the read is one thunk call over the pointer.
            attr = self._ffi_handle_attr(obj, class_name, name, span, node)
            if attr is not None:
                return attr
            self.fail(node, "PS4015", f"{class_name} is an opaque ffi handle and has no attributes")
        if class_name == "ndarray" and not tget(tacc(obj, "type"), "handle"):
            # The ndarray attribute surface (issue #496): the metadata reads
            # call the runtime; any other name fences.
            return self._ndarray_attr(obj, name, span, node)
        if class_name == "Semaphore" and name == "_value":
            return self._abi_call("threading", "Semaphore._value", [obj], _leaf_type("int"), "ps_sem_value", span)
        if class_name == "AsyncSemaphore" and name == "_value":
            # The asyncio semaphore's counter, the same shape the threading
            # one has: an opaque pointer with a read-only count.
            return self._abi_call("asyncio", "Semaphore._value", [obj], _leaf_type("int"), "ps_asem_value", span)
        if class_name == "AsyncProcess" and name == "returncode":
            # The async subprocess's exit code (issue #1224): the runtime
            # owns the child, so the read is a call into the record. The
            # code is -1 while the child still runs, where CPython's
            # returncode is None.
            return self._abi_call("asyncio", "Process.returncode", [obj], _leaf_type("int"), "ps_aproc_code_of", span)
        if class_name in {"Popen", "PopenText"} and name in {"pid", "returncode", "stdout", "stderr", "stdin"}:
            # The sync child handle's surface (issue #1345): the pid is a
            # read into the record, the return code is the tagged
            # `int | None` (None is the child that still runs, CPython's
            # exact shape), and the three stream names hand back the pipe
            # handle over the child (the same handle every spelling
            # reads, the buffers live on the child). The stream handles
            # are never None here, where CPython answers None for an
            # unpiped stream.
            if name == "pid":
                return self._abi_call("subprocess", "Popen.pid", [obj], _leaf_type("int"), "ps_popen_pid", span)
            if name == "returncode":
                return _reaped_fill(self, obj, span, node)
            stream = {"stdout": 0, "stderr": 1, "stdin": 2}[name]
            return self._abi_call(
                "subprocess",
                f"Popen.{name}",
                [obj, _const_int_node(stream, span)],
                _class_type("PopenPipeText" if class_name == "PopenText" else "PopenPipe"),
                "ps_popen_pipe",
                span,
            )
        if class_name == "Thread" and name == "name":
            return self._abi_call("threading", "Thread.name", [obj], _leaf_type("str"), "ps_thread_name2", span)
        if class_name == "Thread" and name == "daemon":
            return self._abi_call("threading", "Thread.daemon", [obj], _leaf_type("bool"), "ps_thread_daemon", span)
        info = self.classes.get(class_name)
        if info is None:
            self.fail(node, "PS2001", f"{class_name} has no fields")
        # The http.server handler's request-backed attributes (issue #1270,
        # slice 2): `self.path`, `self.headers`, `self.rfile` and
        # `self.wfile` read the request and response records the accept
        # loop parked on the instance, so they are runtime calls and not
        # plain field reads. The hook runs before the field table: the
        # base class declares the four names so the checker sees them, but
        # their values live in the runtime records, not in the instance.
        handler_attr = self._http_handler_attr(node, obj, name, span)
        if handler_attr is not None:
            return handler_attr
        # The http.server server's bound-address attributes (issue #1270,
        # slice 2): `server.server_port` and `server.server_address` are
        # runtime reads over the server record, not instance fields.
        if class_name == "HTTPServer":
            from pyscriptc.restlower._httpserver import server_attr

            server_hook = server_attr(self, node, span, obj)
            if server_hook is not None:
                return server_hook
        # The asyncio server's bound socket (issue #1281, slice 2):
        # `server.sockets` is a runtime read over the server record, not an
        # instance field.
        if class_name == "Server":
            from pyscriptc.restlower._asyncio_server import server_attr as asyncio_server_attr

            asyncio_hook = asyncio_server_attr(self, node, span, obj)
            if asyncio_hook is not None:
                return asyncio_hook
        for field in tacc(info, "fields"):
            if tacc(field, "name") == name:
                return _attr_node(obj, name, tacc(field, "type"), span)
        if tget(tacc(obj, "type"), "optional") and _maybe_type_kind(tget(tacc(obj, "type"), "elem", {})) == "class":
            # `x.f` on a `T | None` cell reads through `_val` once the tag
            # is proven set; an unset tag raises AttributeError.
            return self._lookup_attr(self._opt_payload(obj, name, span), name, span, node, expect)
        # A class-level constant reads through the instance when no instance
        # field shadows it.
        const = self._class_const(class_name, name)
        if const is not None:
            if tget(const, "kind") == "tuple-const":
                return self._materialize_tuple(tacc(const, "elems"), span)
            return tmerge(const, {"span": span})
        # A runtime class attribute reads through the instance too: the value
        # lives in the class's slot, not in the instance's field table.
        runtime = self._class_runtime_attr(class_name, name)
        if runtime is not None:
            owner, attr_type = runtime
            dispatched = self._descriptor_read(owner, name, attr_type, obj, class_name, span, node)
            if dispatched is not None:
                return dispatched
            return self._class_attr_read(owner, name, attr_type, span)
        property_sig = tget(info, "methods", {}).get(name)
        property_contract = False
        if property_sig is None:
            property_sig = self._contract_method_sig(class_name, name)
            property_contract = property_sig is not None
        if tget(info, "method_kind", {}).get(name) == "property" and property_sig is not None:
            sig = property_sig
            entries, mismatch = self._virtual_dispatch_entries(class_name, name, sig, "property")
            if mismatch is not None:
                self.fail(
                    node,
                    "PS2001",
                    f"{class_name}.{name} has a property override on {mismatch} with a different signature",
                )
            if entries:
                return self._virtual_dispatch_prepared(span, obj, class_name, name, sig, entries, [], property_contract)
            if property_contract:
                message = dict_to_node(_const_str(f"{class_name}.{name} has no concrete implementation", span))
                chain = [_ir.raise_stmt("AttributeError", _mk_span(span), -1, message)]
                return _ir.chain_node(chain, _name("unreachable", sig[1], span), sig[1], span)
            owner = self._emit_owner(class_name, name)
            return _function_call(f"cls.{owner}.{name}", [obj], sig[1], span)
        if tget(info, "method_kind", {}).get(name) == "cached_property":
            # The cached property's read (issue #440): the accessor method
            # owns the first-read compute and every later read answers the
            # instance slot, the way CPython's descriptor does.
            owner = self._emit_owner(class_name, name)
            sig = tacc(tacc(info, "methods"), name)
            return _function_call(f"cls.{owner}.__cached_{name}", [obj], sig[1], span)
        hook = self._getattr_hook(class_name)
        if hook is not None:
            return self._getattr_hook_call(hook, obj, name, span, node, expect)
        attr = path_attr(name) if class_name == "Path" else None
        if attr is not None:
            typ, symbol = attr
            return self._abi_call("pathlib", name, [obj], typ, symbol, span)
        if synth_method(class_name, name) is not None:
            self.fail(node, "PS2002", f"{class_name}.{name} is a function and is not a value")
        # A classmethod body's `cls.<method>` reads the bound method off the
        # class object (issue #447). The static answer is the closure over
        # the emitted method record; a classmethod's record already takes
        # the class id, an instance method's takes the implicit self.
        sig = tacc(info, "methods").get(name)
        if sig is not None and tget(info, "method_kind", {}).get(name) in {"class", "static", "method"}:
            from pyscriptc.lower._expr import _closure_node

            owner = tget(info, "method_owner", {}).get(name, class_name)
            kind = tacc(info, "method_kind").get(name)
            params = (
                [tacc(param, "type") for param in sig[0][1:]]
                if kind == "class"
                else [tacc(param, "type") for param in sig[0]]
            )
            return _closure_node(f"cls.{owner}.{name}", {"kind": "func", "params": params, "return": sig[1]}, span)
        note = annotation_note(name)
        if note is not None:
            self.fail(node, "PS2001", note)
        self.fail(node, "PS2001", f"{class_name}.{name} is not a field")
        raise AssertionError("unreachable")

    def _property_setter(self, class_name: str, attr: str) -> tuple[str, list[dict[str, Any]], dict[str, Any]] | None:
        """The property setter of `class_name.attr`, or None.

        D4a (issue #439): a class that defines a `@property` getter and
        the matching `@<name>.setter` lowers the setter as the property's
        write path. The returned triple is the defining class, the
        setter's parameter list and its return type; None means the class
        has no setter for that name (a getter alone stays read-only).
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        sig = tget(info, "setters", {}).get(attr)
        if sig is None:
            return None
        owner = tget(info, "setter_owner", {}).get(attr, class_name)
        # The write path belongs to the property the receiver resolves, not
        # to any setter in the MRO: a subclass that redefines the getter
        # without a setter replaces the property, and CPython's write then
        # raises AttributeError.
        prop_owner = tget(info, "method_owner", {}).get(attr, class_name)
        if prop_owner != owner:
            return None
        return owner, sig[0], sig[1]

    def _setter_emit_owner(self, class_name: str, attr: str) -> str:
        """The class that emitted `cls.{?}.{attr}.__set__` for a receiver.

        The setter walks the MRO the same way `_emit_owner` does: the owner
        itself emits the setter, and every class whose primary chain does
        not contain the owner emits its own monomorphized copy.
        """
        info = self.classes[class_name]
        owner = tget(info, "setter_owner", {}).get(attr, class_name)
        for name in tget(info, "mro", [class_name]):
            xinfo = self.classes.get(name)
            if xinfo is None or not thas(tget(xinfo, "setters", {}), attr):
                continue
            if name == owner or not thas(tget(xinfo, "chain", {name}), owner):
                return name
        return owner

    def _class_const(self, class_name: str, attr: str) -> dict[str, Any] | None:
        """The class-level constant `attr` of `class_name`, or None.

        A method defined on the class itself wins over a same-named
        constant, matching the class dictionary's own-name precedence;
        ancestors' methods do not shadow it.
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        const = (tget(info, "constants") or {}).get(attr)
        if const is None or tget(info, "method_owner", {}).get(attr) == class_name:
            return None
        return const

    def _getattr_hook(self, class_name: str) -> tuple[str, dict[str, Any]] | None:
        """The first `__getattr__` definer in the MRO, as (owner, signature).

        None means no lowered class in the MRO defines the hook, or the
        definition is not the one supported shape: a plain instance method
        taking exactly `self` and one `str`. A `@property`, `@staticmethod` or
        `@classmethod` spelling, and a generator (`def ... -> Generator`) body,
        stay refused: the signature never becomes dispatchable, so the read
        site keeps its ordinary fence and D1's refusal is not quietly lifted
        for shapes this lowering cannot call (issue #434). A definition whose
        signature fenced never lands in `method_owner` either, so a partial
        refusal still refuses.
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        for ancestor in tget(info, "mro", [class_name]):
            ancestor_info = self.classes.get(ancestor)
            if ancestor_info is None:
                continue
            if tget(tget(ancestor_info, "method_owner", {}), "__getattr__") != ancestor:
                continue
            if tget(tget(ancestor_info, "method_kind", {}), "__getattr__", "method") != "method":
                return None
            params, _ = tacc(tacc(ancestor_info, "methods"), "__getattr__")
            if len(params) != 2 or _maybe_type_kind(tget(params[1], "type", {})) != "str":
                return None
            return ancestor, tacc(tacc(ancestor_info, "methods"), "__getattr__")
        return None

    def _getattr_hook_call(
        self,
        hook: tuple[str, Any],
        obj: dict[str, Any],
        name: str,
        span: dict[str, Any],
        node: ast.AST,
        expect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """An unknown-name READ on a class with `__getattr__`: a direct call.

        The name rides as a compile-time string constant, so the hook is a
        plain two-argument call and the class layout never grows a name cell.
        The hook's declared return type must cover the read site: a hook that
        claims `int` cannot feed a `str` read, and that is a named fence, not
        a silent wrong-type load (issue #434).
        """
        owner, (params, ret) = hook
        if tget(ret, "optional"):
            self.fail(
                node,
                "PS4204",
                f"{owner}.__getattr__ returns {_show(ret)}; the return type must cover the read site exactly",
            )
            raise AssertionError("unreachable")
        if _type_kind(ret) in {"none"}:
            self.fail(
                node,
                "PS4204",
                f"{owner}.__getattr__ returns {_show(ret)}; a read needs a value type",
            )
            raise AssertionError("unreachable")
        if expect is not None and not types_equal(ret, expect):
            self.fail(
                node,
                "PS4204",
                f"{owner}.__getattr__ returns {_show(ret)}, the read site expects {_show(expect)}",
            )
            raise AssertionError("unreachable")
        return _function_call(
            f"cls.{owner}.__getattr__",
            [obj, _const_str_node(name, span)],
            copy.deepcopy(ret),
            span,
        )

    def _setattr_hook(self, class_name: str) -> tuple[str, dict[str, Any]] | None:
        """The first `__setattr__` definer in the MRO, as (owner, signature).

        None means no lowered class in the MRO defines the hook, or the
        definition is not the one supported shape: a plain instance method
        taking exactly `self`, one `str` and one value. A `@property`,
        `@staticmethod` or `@classmethod` spelling, a generator body and a
        wrong parameter list stay refused: the signature never becomes
        dispatchable, so the write site keeps its ordinary fence and D1's
        refusal is not quietly lifted for shapes this lowering cannot call
        (issue #436). A definition whose signature fenced never lands in
        `method_owner` either, so a partial refusal still refuses.
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        for ancestor in tget(info, "mro", [class_name]):
            ancestor_info = self.classes.get(ancestor)
            if ancestor_info is None:
                continue
            if tget(tget(ancestor_info, "method_owner", {}), "__setattr__") != ancestor:
                continue
            if tget(tget(ancestor_info, "method_kind", {}), "__setattr__", "method") != "method":
                return None
            params, ret = tacc(tacc(ancestor_info, "methods"), "__setattr__")
            if len(params) != 3 or _maybe_type_kind(tget(params[1], "type", {})) != "str":
                return None
            if _maybe_type_kind(ret) != "none":
                return None
            return ancestor, tacc(tacc(ancestor_info, "methods"), "__setattr__")
        return None

    def _setattr_hook_call(
        self,
        hook: tuple[str, Any],
        obj: dict[str, Any],
        name: str,
        value: dict[str, Any],
        span: dict[str, Any],
        node: ast.AST,
    ) -> dict[str, Any]:
        """An unknown-name WRITE on a class with `__setattr__`: a direct call.

        The name rides as a compile-time string constant, so the hook is a
        plain three-argument call and the class layout never grows a name
        cell.
        """
        owner, (params, ret) = hook
        return _function_call(
            f"cls.{owner}.__setattr__",
            [obj, _const_str_node(name, span), value],
            copy.deepcopy(ret),
            span,
        )

    def _has_attr(self, obj: dict[str, Any], name: str) -> bool:
        if _type_kind(tacc(obj, "type")) != "class":
            return False
        class_name = tacc(tacc(obj, "type"), "name")
        info = self.classes.get(class_name)
        if info is None:
            return False
        if any(tacc(field, "name") == name for field in tacc(info, "fields")):
            return True
        if tget(info, "method_kind", {}).get(name) == "property":
            return True
        if class_name == "Path" and path_attr(name) is not None:
            return True
        return synth_method(class_name, name) is not None


def _assigned_fields(body: list[ast.stmt]) -> set[str]:
    found: set[str] = set()
    for stmt in body:
        target = None
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AugAssign):
            target = stmt.target
        elif isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
            found.add(target.attr)
        for child in ast.iter_child_nodes(stmt):
            if isinstance(child, ast.stmt):
                found |= _assigned_fields([child])
    return found


def _nt_fields(node: ast.expr) -> list[str] | None:
    """namedtuple field names: a str constant split on commas/whitespace or a list of them."""
    if _plain_const_kind(node) == "str":
        names = node.value.replace(",", " ").split()
        return names if names else None
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        names = [elt.value for elt in node.elts if _plain_const_kind(elt) == "str"]
        return names if len(names) == len(node.elts) else None
    return None
