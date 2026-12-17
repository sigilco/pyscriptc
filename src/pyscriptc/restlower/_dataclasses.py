# SPDX-License-Identifier: Apache-2.0
"""`dataclasses.field` (issue #1279, #444).

`@dataclass` is the closed dataclass form; `field` is its one lowered
companion. `default_factory=list|dict|set` names the per-instance default:
every construction that omits the field gets a fresh container instead of
one shared object (CPython raises ValueError for a plain mutable default,
so the factory spelling is the only mutable one supported source can
carry). A callable factory (`default_factory=make` or a lambda) lowers to
the callable value and is called per construction.

`default=<constant>` (issue #444) is the spelled-out form of the bare
assignment default: the construction site that omits the argument plays
the constant, exactly the rule the equivalent `x: T = const` spelling
follows. `default=None` on an `Optional` field rides the same marker and
the construction site boxes the None. `repr=<bool>` and `compare=<bool>`
(issue #452) name whether the field rides the synthesized `__repr__` and
`__eq__`: the flags ride the marker and the two generated bodies honor
them. `init=False` (issue #452) takes the field out of the constructor:
the generated `__init__` writes the field's default (or the factory's
value) and takes no parameter for it. Other keyword names (`kw_only=`,
`hash=`) keep the fence.

The handler returns the `factory-default` marker record: it is not an IR
node, the construction site that omits the argument replays the factory,
the same rule the tuple-default marker follows.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.ctfe import MISSING, evaluate_ast
from pyscriptc.lower._core import _attr
from pyscriptc.lower._core import _show as _show_type
from pyscriptc.lower._expr import _class_call
from pyscriptc.tacc import tacc, thas, tget, tisnode, titems, tset

#: The container factories the marker names directly: the construction
#: site builds the empty container of the field's type, so no callable
#: value is lowered.
CONTAINER_FACTORIES = frozenset({"list", "dict", "set"})

#: The keyword that names the field in the dataclass metadata and not in
#: the class's own value semantics (issue #444). CPython stores the
#: mapping for the serializer libraries to read; the instance, the repr,
#: the compare and the constructor never see it, so the lowered subset
#: accepts and drops it.
IGNORED_KEYWORDS = frozenset({"metadata"})

#: The boolean flags that name whether the field rides the synthesized
#: `__repr__` and `__eq__` (issue #452). CPython reads them off the
#: field spec and drops the field from the matching body; the lowered
#: subset does the same.
FLAG_KEYWORDS = frozenset({"repr", "compare"})

#: The keyword that takes the field out of the constructor (issue #452).
#: CPython's `init=False` field is not a constructor parameter: the
#: generated `__init__` writes the field's default (or calls the
#: factory) instead.
INIT_KEYWORD = "init"


def _flag_value(lo: Any, kw: ast.keyword) -> int:
    """The value of a `repr=`/`compare=`/`init=` keyword: 1 or 0.

    CPython takes any truthy object, but the lowered subset reads a
    constant `True` or `False` — computed boolean expressions fold
    through the shared compile-time evaluator (issue #1773), while a
    name or a call would need a runtime value, and the flags decide the
    generated body at compile time. The value rides the marker as an
    int, the shape the compiler's own dict values take.
    """
    value = evaluate_ast(kw.value)
    if value is MISSING or not isinstance(value, bool):
        lo.fail(kw, "PS2002", f"field({kw.arg}=...) takes True or False")
    if value:
        return 1
    return 0


def _dataclass_field(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    """The `field(default_factory=...)` / `field(default=...)` marker record.

    `expect` is the annotation's field type when the assignment carries
    one. The factory must leave a fresh value per construction, so the
    marker stores the factory and the field type.

    A container factory (`list`, `dict`, `set`) rides by name: the
    construction site builds the empty container of the field's type. A
    callable factory rides as its AST node: the class-body collect pass
    runs before the module's function signatures are known, so the
    callable value is lowered in the class body pass, where the module
    functions are in scope.

    A `default=<constant>` (issue #444) rides the same marker with the
    constant AST stashed: the class body pass folds it against the
    annotation, the same rule the equivalent `x: T = const` spelling
    follows.

    The `repr=` and `compare=` flags (issue #452) ride every marker as
    `repr` and `compare` keys, so the generated `__repr__` and `__eq__`
    bodies read the field's flag and drop the field the way CPython
    does.
    """
    if node.args:
        lo.fail(node, "PS2002", "field takes keyword arguments only")
    flags: dict[str, int] = {}
    for kw in node.keywords:
        if kw.arg is None:
            lo.fail(kw, "PS2002", "**kwargs are not lowered")
        if kw.arg in IGNORED_KEYWORDS:
            # `metadata=` names the field in the dataclass metadata, not
            # in the class's own value semantics: CPython stores the
            # mapping for the serializer libraries to read, and the
            # instance, the repr, the compare and the constructor never
            # see it. The lowered subset has no metadata surface, so the
            # keyword is accepted and dropped.
            continue
        if kw.arg in FLAG_KEYWORDS:
            flags[kw.arg] = _flag_value(lo, kw)
            continue
        if kw.arg == INIT_KEYWORD:
            tset(flags, INIT_KEYWORD, _flag_value(lo, kw))
            continue
        if kw.arg not in {"default_factory", "default"}:
            lo.fail(kw, "PS2002", f"field({kw.arg}=...) is not lowered; use default or default_factory")
    default_kw = next((kw for kw in node.keywords if kw.arg == "default"), None)
    factory_kw = next((kw for kw in node.keywords if kw.arg == "default_factory"), None)
    if default_kw is not None and factory_kw is not None:
        lo.fail(node, "PS2002", "field takes default or default_factory, not both")
    if factory_kw is None and default_kw is None:
        # `field(init=False)` alone is legal: the class body pass reports
        # the missing default (the constructor takes no parameter and
        # CPython leaves the field unset, which the lowered struct cannot
        # spell). Every other flag-less call needs a value to ride.
        if flags.get(INIT_KEYWORD) != 0:
            lo.fail(node, "PS2002", "field lowers default or default_factory")
        return {"kind": "field-const-default", "default_ast": None, "type": expect or {}, **flags}
    if factory_kw is None:
        # `field(default=...)`: the constant form of the bare assignment
        # default (issue #444). The marker defers to the class body pass,
        # which folds the AST against the annotation.
        assert default_kw is not None
        return {"kind": "field-const-default", "default_ast": default_kw.value, "type": expect or {}, **flags}
    factory = factory_kw.value
    if isinstance(factory, ast.Name) and factory.id in CONTAINER_FACTORIES:
        # The container factories ride by name: the construction site
        # builds the empty container of the field's type.
        return {"kind": "factory-default", "factory": None, "name": factory.id, "type": expect or {}, **flags}
    return {
        "kind": "factory-default",
        "factory": None,
        "name": None,
        "factory_ast": factory,
        "type": expect or {},
        **flags,
    }


def container_factory(marker: dict[str, Any]) -> str | None:
    """The container factory name (`list`, `dict`, `set`), or None when the
    marker holds a callable factory."""

    if tget(marker, "factory") is not None:
        return None
    name = tget(marker, "name")
    if not isinstance(name, str):
        return None
    return name


def factory_value(marker: dict[str, Any]) -> dict[str, Any] | None:
    """The lowered callable value the marker holds, or None when the
    marker names a container factory or still carries the AST node."""

    value = tget(marker, "factory")
    if value is None:
        return None
    assert isinstance(value, dict)
    return value


def factory_ast(marker: dict[str, Any]) -> ast.expr | None:
    """The factory AST node the marker carries, or None when the marker
    names a container factory."""

    node = tget(marker, "factory_ast")
    if node is None:
        return None
    assert isinstance(node, ast.expr)
    return node


def marker_type(marker: dict[str, Any]) -> dict[str, Any]:
    """The field type the marker carries."""

    typ: dict[str, Any] = tacc(marker, "type")
    return typ


def _dataclass_replace(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    """`dataclasses.replace(obj, **changes)` (issue #1819): a copy of the
    instance with the named fields swapped.

    The class is statically known, so the call lowers to the constructor
    spelled positionally in init order: each parameter answers the keyword
    of the same name when the change set carries it and the field read off
    the original otherwise. CPython raises TypeError for a name that is not
    a field and ValueError for an init=False one, so both spellings fence
    honestly here rather than compile a wrong answer; the same goes for a
    receiver that is not a closed dataclass. Positional arguments beyond
    the instance and double-starred changes keep the generic fences.
    """
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "dataclasses.replace takes the instance and keyword changes")
    obj = lo._expr(node.args[0])
    otype = tacc(obj, "type")
    if tacc(otype, "kind") != "class":
        lo.fail(node, "PS2002", "dataclasses.replace needs a dataclass instance")
    name = str(tacc(otype, "name"))
    info = lo.classes.get(name)
    if info is None or tget(info, "generated_init") != "dataclass":
        lo.fail(node, "PS2002", f"dataclasses.replace needs a dataclass instance, not {_show_type(otype)}")
    init = tget(tacc(info, "methods"), "__init__")
    if init is None:
        lo.fail(node, "PS2002", f"dataclasses.replace needs a dataclass instance, not {_show_type(otype)}")
    params = [param for param in init[0] if tacc(param, "name") != "self"]
    init_names = {tacc(param, "name") for param in params}
    field_types: dict[str, Any] = {}
    for field in tget(info, "fields") or []:
        field_types[tacc(field, "name")] = tacc(field, "type")
    changes: dict[str, ast.expr] = {}
    for kw in node.keywords:
        if kw.arg is None:
            lo.fail(kw, "PS2003", "**changes are not lowered; spell the field names")
        if kw.arg not in field_types:
            # CPython raises TypeError for a name the dataclass does not
            # carry; the compile cannot spell that raise, so it fences.
            lo.fail(kw, "PS2002", f"{name} has no field {kw.arg}")
        if kw.arg not in init_names:
            # CPython raises ValueError when the change names an init=False
            # field; the compile fences for the same reason.
            lo.fail(kw, "PS2002", f"{name}.{kw.arg} is not an init field")
        if kw.arg in changes:
            lo.fail(kw, "PS2002", f"replace names {kw.arg} twice")
        changes[kw.arg] = kw.value
    args: list[dict[str, Any]] = []
    for param in params:
        pname = tacc(param, "name")
        if pname in changes:
            args.append(lo._expr(changes[pname]))
            continue
        ftype = field_types.get(pname)
        if ftype is None:
            lo.fail(node, "PS2002", f"{name}.{pname} is not an init field")
        args.append(_attr(obj, pname, ftype, span))
    return _class_call(name, args, dict(otype), span)
