"""Leaf definitions shared by every module in the `lower` package.

`Fence`, `Binding`, and the small pure helpers live here so sibling modules
(`_stdlib.py`, `__init__.py`) can import them without a cycle. Moved verbatim
from `lower.py`; no signature or behavior change.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc import _irnode as _ir
from pyscriptc._irnode import P_FLOAT, P_INT, P_STR, t_leaf
from pyscriptc.builtins import EXCEPTIONS
from pyscriptc.ir import types_equal
from pyscriptc.tacc import tacc, tget, thas, titems, tset, tupdate
from pyscriptc.tirserde import dict_to_node, dict_to_span, dict_to_type


def _mk_span(span: dict[str, Any]) -> Any:
    """The Span record the dict-IR span spells."""

    return dict_to_span(span)


def _mk_type(typ: dict[str, Any]) -> Any:
    """The T record the dict-IR type spells.

    A tagged union's arm list has no typed-record spelling yet, so it stays
    the raw dict the serializer already passes through losslessly.
    """
    if isinstance(typ, dict) and _carries_union(typ):
        return typ
    return dict_to_type(typ)


def _carries_union(typ: dict[str, Any]) -> bool:
    """Whether a type tree carries a mixed/scalar tagged union.

    The typed `T` record has no arm-list spelling yet, so any enclosing
    optional, container or signature type has to stay a raw dict as well;
    converting the outer shell would silently strip the union's arms.
    """
    if not isinstance(typ, dict):
        return False
    if tget(typ, "union"):
        return True
    for key in ("elem", "key", "value", "return"):
        inner = tget(typ, key)
        if isinstance(inner, dict) and _carries_union(inner):
            return True
    for key in ("params", "arms", "tuple_template"):
        for inner in tget(typ, key) or []:
            if isinstance(inner, dict) and _carries_union(inner):
                return True
    return False


def _type_rt(typ: dict[str, Any]) -> dict[str, Any]:
    """The exact type dict one dict-IR type spells, through the T record."""

    return dict_to_type(typ)


def _type_kind(typ: dict[str, Any]) -> str:
    """The kind tag of a type record: int, float, bool, str, bytes, list,
    dict, class, exc, func, any or none. Every type dispatch reads the
    record through this accessor instead of the raw dict key."""

    kind: str = tacc(typ, "kind")
    return kind


def _maybe_type_kind(typ: dict[str, Any]) -> str | None:
    """The kind tag of a type record, or None when the record carries no
    kind. Optional-shape dispatch reads the record through this accessor
    instead of the raw dict key."""

    if not thas(typ, "kind"):
        return None
    kind: str = tacc(typ, "kind")
    return kind


def _node_kind(node: dict[str, Any]) -> str:
    """The kind tag of a dict-IR node (assign, expr, raise, ...). Statement
    and expression dispatch reads the node through this accessor instead of
    the raw dict key."""

    kind: str = tacc(node, "kind")
    return kind


def _maybe_node_kind(node: dict[str, Any]) -> str | None:
    """The kind tag of a dict-IR node, or None when the node carries no
    kind. Optional-shape dispatch reads the node through this accessor
    instead of the raw dict key."""

    if not thas(node, "kind"):
        return None
    kind: str = tacc(node, "kind")
    return kind


def _node_type(node: dict[str, Any]) -> dict[str, Any]:
    """The type record a dict-IR node carries. A consumer of the node's
    type reads it through this accessor instead of the raw dict key."""

    typ: dict[str, Any] = tacc(node, "type")
    return typ


def _node_type_kind(node: dict[str, Any]) -> str:
    """The kind tag of the type record a dict-IR node carries. A dispatch
    on the node's own type reads it through this accessor instead of the
    raw nested dict key."""

    return _type_kind(_node_type(node))


def _maybe_node_type_kind(node: dict[str, Any]) -> str | None:
    """The kind tag of the type record a dict-IR node carries, or None when
    the node carries no type record or the type record carries no kind."""

    if not thas(node, "type"):
        return None
    return _maybe_type_kind(_node_type(node))


def _flag(record: dict[str, Any], name: str) -> bool:
    """The truthiness of an optional bool field on a dict-IR record
    (`identity`, `frozen`, `set`), or False when the field is absent."""

    if not thas(record, name):
        return False
    flag: bool = tacc(record, name)
    return flag


def _dict_field(record: dict[str, Any], name: str) -> dict[str, Any] | None:
    """The sub-record under `name`, or None when absent or not a record."""

    if not thas(record, name):
        return None
    field: dict[str, Any] = tacc(record, name)
    if not isinstance(field, dict) and not hasattr(field, "__dataclass_fields__"):
        return None
    return field


def _list_field(record: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """The list of sub-records under `name`, or [] when absent."""

    if not thas(record, name):
        return []
    items: list[dict[str, Any]] = tacc(record, name)
    return items


def _const_str_value(node: dict[str, Any]) -> str:
    """The text payload of a str const node."""

    value: str = tacc(node, "value")
    return value


class Fence(Exception):
    # The resolved class base, set on the class-base fences (issue #1313).
    # `expression` is the spelling the user wrote, `module` the module it
    # resolved to (empty when the base resolves to nothing), `kind` the
    # census kind `pyscriptc.classbase` names. The canonical TIR hash walks
    # a fixed set of fence sections, so these keys never move a digest.
    def __init__(
        self,
        code: str,
        message: str,
        span: dict[str, Any],
        function: str | None,
        base: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.span = span
        self.function = function
        self.base = base

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        tset(out, "code", self.code)
        tset(out, "message", self.message)
        tset(out, "function", self.function)
        tset(out, "span", self.span)
        if self.base is not None:
            tset(out, "baseExpression", tget(self.base, "expression", ""))
            tset(out, "baseModule", tget(self.base, "module", ""))
            tset(out, "baseKind", tget(self.base, "kind", ""))
        return out


class Binding:
    def __init__(
        self,
        kind: str,
        module: str,
        attr: str,
        queued: bool,
        typ: dict[str, Any] | None = None,
        rooted: bool = False,
    ) -> None:
        self.kind = kind
        self.module = module
        self.attr = attr
        self.queued = queued
        self.type = typ
        # True when `import urllib.parse` binds `urllib`, not the whole module.
        self.rooted = rooted


def _assign(target: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    # The direct dict shape: the typed round-trip embeds the value tree
    # unchanged, so inflating it only to re-serialize is pure cost - and the
    # bulk-literal tables make that cost the compile's center (issue #1922).
    return {"kind": "assign", "target": target, "value": value, "span": span}


def irnode_assign(target: str, value: dict[str, Any], span: dict[str, Any]) -> Any:
    return _ir.assign(target, dict_to_node(value), _mk_span(span))


def _const_str_join(parts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any] | None:
    """Module-level f-string pieces that are already str constants are one str constant."""

    if any(_maybe_node_kind(part) != "const" or _maybe_node_type_kind(part) != "str" for part in parts):
        return None
    text = "".join(str(_const_str_value(part)) for part in parts)
    return _const_str(text, span)


def _concat_str(parts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any]:
    if not parts:
        return _const_str("", span)
    acc = parts[0]
    for part in parts[1:]:
        acc = _ir.binary(
            "+",
            dict_to_node(acc),
            dict_to_node(part),
            t_leaf("str"),
            _mk_span(span),
        )
    return acc


def _const_list_concat(left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any] | None:
    """Two constant lists of one element type are one list. A runtime list stays fenced."""

    if _maybe_node_kind(left) != "list" or _maybe_node_kind(right) != "list":
        return None
    ltyp = _node_type(left)
    rtyp = _node_type(right)
    if _type_kind(ltyp) != "list" or _type_kind(rtyp) != "list":
        return None
    if _flag(ltyp, "set") or _flag(rtyp, "set"):
        return None
    lelem: dict[str, Any] = tacc(ltyp, "elem")
    relem: dict[str, Any] = tacc(rtyp, "elem")
    if not types_equal(lelem, relem):
        return None
    # The direct dict shape, same as `_list_node` in `_expr`: the elements
    # embed unchanged either way (issue #1922).
    return {
        "kind": "list",
        "elems": [*tacc(left, "elems"), *tacc(right, "elems")],
        "type": {"kind": "list", "elem": tacc(tacc(left, "type"), "elem")},
        "span": span,
    }


def _name(name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    # The direct dict shape: the typed round-trip re-serializes the inputs
    # key for key into exactly this record, and the construction sites are
    # hot enough (the bulk-literal tables) for the machinery to dominate.
    return {"id": name, "kind": "name", "type": typ, "span": span}


def _const_int(value: int, span: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "const", "value": str(value), "type": {"kind": "int"}, "span": span}


def _int_text(value: str) -> bool:
    body = value[1:] if value.startswith("-") else value
    return bool(body) and body.isdigit()


def _static_int(expr: dict[str, Any]) -> int | None:
    if _maybe_node_kind(expr) == "const" and _maybe_node_type_kind(expr) == "int" and thas(expr, "value"):
        value: str = tacc(expr, "value")
        if isinstance(value, str) and _int_text(value):
            return int(value)
    if _maybe_node_kind(expr) == "unary" and thas(expr, "op") and thas(expr, "operand"):
        op: str = tacc(expr, "op")
        operand: dict[str, Any] = tacc(expr, "operand")
        if op == "-" and operand is not None and not isinstance(operand, (str, int, bool, list)):
            inner = _static_int(operand)
            if inner is not None:
                return -inner
    return None


def _const_bool(value: bool, span: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "const", "value": value, "type": {"kind": "bool"}, "span": span}


def _const_none(span: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "const", "value": None, "type": {"kind": "none"}, "span": span}


def _const_truthy(value: dict[str, Any] | None) -> bool | None:
    """Python truthiness of a folded constant. None means not decidable."""
    if value is None:
        return None
    kind = _node_kind(value)
    if kind == "const":
        typ = _node_type_kind(value)
        if typ == "bool":
            payload: bool = tacc(value, "value")
            return bool(payload)
        if typ == "int":
            itext: str = tacc(value, "value")
            return int(itext) != 0
        if typ == "float":
            ftext: str = tacc(value, "value")
            return float(ftext) != 0.0
        if typ in {"str", "bytes"}:
            stext: str = tacc(value, "value")
            return len(stext) > 0
        if typ == "none":
            return False
        return None
    if kind == "list":
        elems: list[dict[str, Any]] = tacc(value, "elems")
        return len(elems) > 0
    if kind == "dict":
        pairs: list[dict[str, Any]] = tacc(value, "pairs")
        return len(pairs) > 0
    return None


_STDIN_READS = frozenset({"ps_input_line", "ps_stdin_readline"})


def _reads_stdin(value: Any) -> bool:
    """True when a value's tree calls a stdin read.

    A stored module constant re-emits at every read of the name, so an
    `a: str = input()` that stayed a constant would consume one stdin line
    per use of `a`. The read is an effect that runs once, in source order:
    the assignment lowers inside the entry instead.
    """
    if isinstance(value, dict):
        if tget(value, "symbol") in _STDIN_READS:
            return True
        return any(_reads_stdin(child) for child in value.values())
    if hasattr(value, "__dataclass_fields__"):
        if tget(value, "symbol") in _STDIN_READS:
            return True
        return any(_reads_stdin(child) for _, child in titems(value))
    if isinstance(value, list):
        return any(_reads_stdin(child) for child in value)
    return False


def _const_has_name(value: Any) -> bool:
    """True when a lowered tree still carries a `name` reference anywhere.

    Single-file constants reify into their values inline, so a tree that
    still names something — or carries a call, which only cross-module
    re-binding leaves in a constant — is a cross-module reference the
    sibling module's own initializer already evaluates once. Re-emitting it
    in the synthesized module init both breaks name resolution and
    double-runs it.
    """
    if isinstance(value, dict):
        if tget(value, "kind") in {"name", "function", "call"}:
            return True
        return any(_const_has_name(child) for child in value.values())
    if hasattr(value, "__dataclass_fields__"):
        if tget(value, "kind") in {"name", "function", "call"}:
            return True
        return any(_const_has_name(child) for _, child in titems(value))
    if isinstance(value, list):
        return any(_const_has_name(child) for child in value)
    return False


def _const_pure(value: dict[str, Any]) -> bool:
    """True when a stored module constant is a literal tree: evaluating it
    cannot raise and has no effect, so reification at read sites is the
    whole story and no initializer emission is owed (#1655).

    Anything the fold declined — arithmetic, a subscript, an attribute
    read — is potentially raising, which is exactly when the constant must
    still evaluate once at module init for CPython's import-time effect.
    """
    kind = _node_kind(value)
    if kind == "const":
        return True
    if kind in {"list", "tuple-const"}:
        return all(_const_pure(elem) for elem in tacc(value, "elems"))
    if kind == "dict":
        return all(_const_pure(tacc(pair, "key")) and _const_pure(tacc(pair, "value")) for pair in tacc(value, "pairs"))
    return False


def _module_closed(value: dict[str, Any]) -> bool:
    """A storable module constant: no `name` references anywhere inside.

    A `name` points at a prelude temp that only exists inside a function
    body, so storing one at module scope dangles. Every other kind re-emits
    at each read, which is what stored calls and literals already do.

    A value with `identity` set re-emits too, but must NOT: an argparse
    parser keeps runtime state (its registered options), and a list or dict
    keeps its elements, so every read has to be the same object. The
    assignment lowers inside the entry instead.

    The stdin probe runs once at the entry: its walk already descends the
    whole tree, so re-probing at every recursion level was the quadratic
    compile-time walk of #2154. The structural recursion carries on without
    it.
    """
    if _reads_stdin(value):
        return False
    return _module_closed_inner(value)


def _module_closed_inner(value: Any) -> bool:
    """The structural half of `_module_closed`: names, identity, containers."""
    kind = _node_kind(value)
    if kind == "name":
        return False
    if _flag(value, "identity"):
        return False
    if kind in {"list", "tuple-const"}:
        elems: list[dict[str, Any]] = tacc(value, "elems")
        return all(_module_closed_inner(elem) for elem in elems)
    if kind == "dict":
        pairs: list[dict[str, Any]] = tacc(value, "pairs")
        return all(
            _module_closed_inner(tacc(pair, "key")) and _module_closed_inner(tacc(pair, "value")) for pair in pairs
        )
    return True


def _uses_temp_names(value: dict[str, Any], names: set[str]) -> bool:
    """Whether a lowered value references one of the temporary names."""
    if tget(value, "kind") == "name" and tget(value, "id") in names:
        return True
    children = (
        value.values()
        if isinstance(value, dict)
        else [child for _, child in titems(value)]
        if hasattr(value, "__dataclass_fields__")
        else []
    )
    for child in children:
        if isinstance(child, (dict, list)) or hasattr(child, "__dataclass_fields__"):
            if not isinstance(child, list) and _uses_temp_names(child, names):
                return True
            if isinstance(child, list) and any(
                (isinstance(item, dict) or hasattr(item, "__dataclass_fields__")) and _uses_temp_names(item, names)
                for item in child
            ):
                return True
    return False


def module_needs_slot(value: dict[str, Any]) -> bool:
    """A module value whose reads must be the same object every time.

    A container literal (list, dict) and a value already marked with
    `identity` (the argparse parser) hold runtime state. Re-emitting the
    constructor at every read would give each read a fresh copy, so the
    binding takes a global slot instead. A frozen set list keeps the
    constant path: the mutation fence on it needs each read to be a fresh
    copy, and a frozenset has no in-place state to lose.

    Runtime work whose result type is a mutable container — `sorted(xs)`,
    `copy.copy(xs)` — needs the same answer the literal display gets: the
    node is no literal, but the object the call makes is the one every
    read must see. Without it the binding falls through to the constant
    replay, the call re-runs at every read, mutations land on throwaway
    copies, and `len` re-evaluates against the inputs (issue #2318).
    """
    if _flag(value, "frozen"):
        return _flag(value, "identity")
    if _node_kind(value) in {"list", "dict"}:
        return True
    if tacc(tacc(value, "type"), "kind") in {"list", "dict", "set"}:
        return True
    return _flag(value, "identity")


def _len_call(seq: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.call(
        _ir.builtin("len"),
        [dict_to_node(seq)],
        t_leaf("int"),
        _mk_span(span),
        "",
        "",
        -1,
    )


def _binary_int(op: str, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.binary(op, dict_to_node(left), dict_to_node(right), t_leaf("int"), _mk_span(span))


def _compare(op: str, left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.compare(op, dict_to_node(left), dict_to_node(right), t_leaf("bool"), _mk_span(span))


_OP_SYMBOLS = {
    "Add": "+", "Sub": "-", "Mult": "*", "Div": "/", "FloorDiv": "//", "Mod": "%", "Pow": "**",
    "LShift": "<<", "RShift": ">>", "BitOr": "|", "BitAnd": "&", "BitXor": "^", "MatMult": "@",
    "UAdd": "+", "USub": "-", "Invert": "~", "Not": "not",
    "Eq": "==", "NotEq": "!=", "Lt": "<", "LtE": "<=", "Gt": ">", "GtE": ">=",
    "Is": "is", "IsNot": "is not", "In": "in", "NotIn": "not in",
}  # fmt: skip

_NODE_WORDS = {
    "JoinedStr": "f-string", "NamedExpr": "walrus assignment (:=)", "Starred": "starred expression",
    "Await": "await", "Yield": "yield", "YieldFrom": "yield from", "Slice": "slice",
    "Set": "set display", "Dict": "dict display", "Subscript": "subscript", "TemplateStr": "t-string",
    "Interpolation": "t-string interpolation",
}  # fmt: skip


def _op_text(op: ast.AST) -> str:
    """The operator as written in source (`*`, `not in`), not the AST class name (`Mult`)."""
    name = type(op).__name__
    return f"`{_OP_SYMBOLS[name]}`" if name in _OP_SYMBOLS else name


def _node_text(node: ast.AST) -> str:
    """A source-level name for an unsupported expression node, not the AST class name."""
    name = type(node).__name__
    return _NODE_WORDS.get(name, name)


def _show(typ: dict[str, Any]) -> str:
    kind = _type_kind(typ)
    if kind == "list":
        head = "set" if _flag(typ, "set") else "list"
        elem: dict[str, Any] = tacc(typ, "elem")
        return f"{head}[{_show(elem)}]"
    if kind == "dict":
        key: dict[str, Any] = tacc(typ, "key")
        val: dict[str, Any] = tacc(typ, "value")
        return f"dict[{_show(key)}, {_show(val)}]"
    if kind == "class":
        if thas(typ, "label"):
            label: str = tacc(typ, "label")
            return str(label)
        name: str = tacc(typ, "name")
        return str(name)
    if kind == "iter":
        elem_t: dict[str, Any] = tacc(typ, "elem")
        return f"iter[{_show(elem_t)}]"
    if kind == "union":
        return " | ".join(_show(arm) for arm in typ.get("arms", []))
    if kind == "any":
        return "Any"
    if thas(typ, "phantom"):
        mark: str = tacc(typ, "phantom")
        return str(mark)
    return str(kind)


def _plain_const_kind(node: ast.expr) -> str | None:
    """A str constant or an int constant. Bool is not an int here."""
    if not isinstance(node, ast.Constant) or isinstance(node.value, bool):
        return None
    if isinstance(node.value, str):
        return "str"
    if isinstance(node.value, int):
        return "int"
    return None


def _ir_kinds_of(node: ast.expr) -> set[str]:
    """The IR kinds one lowering pass over `node` could emit, structurally.

    The inference peek uses it to refuse expressions whose value is
    produced outside the emitted IR (abi thunks, handle frees and
    consumes): the peek lowers the expression a second time, and a runtime
    call must not run twice. The shape is a manifest ffi call, not a plain
    method dispatch: an attribute call whose receiver is a name is a value
    read plus a pure method, safe to lower twice; an attribute call on a
    computed receiver (a call result, a subscript) may be a handle verb.
    Attribute reads on a name (`mod.func(x)` style) are module calls, and
    so is any call whose callee is a bare name.
    """

    def _safe_receiver(value: ast.expr, depth: int) -> bool:
        if isinstance(value, ast.Name):
            return True
        if depth >= 4:
            return False
        if isinstance(value, ast.Call):
            # `g().method()`: the receiver's type comes from a lowered call
            # the peek evaluates speculatively, and the dispatch itself is
            # pure. Recurse into the callee shape instead of refusing.
            return _safe_callee(value.func, depth + 1)
        return False

    def _safe_callee(func: ast.expr, depth: int = 0) -> bool:
        if isinstance(func, ast.Name):
            return True
        if isinstance(func, ast.Attribute):
            if isinstance(func.value, ast.Constant):
                # `'-'.join(parts)`: a str method dispatch, pure.
                return True
            if isinstance(func.value, ast.Attribute) and isinstance(func.value.value, ast.Name):
                # `os.path.basename(p)`: a module chain callee, a lowered
                # rest call, not a handle verb on a computed receiver.
                return True
            return _safe_receiver(func.value, depth)
        return False

    found: set[str] = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Call) and not _safe_callee(item.func):
            found.add("consume")
    return found


def _peek_annotated_params(lowerer: Any, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, dict[str, Any]]:
    """The typed parameters of one `def`, as an IR local table.

    The return peek lowers returned expressions to learn their types, so
    the body's typed parameters must resolve like they do in a real body.
    An annotation is the fact; a default of a proven type is the same fact
    the signature pass binds (`def f(times=3)` reads `times: int`). A
    parameter with neither stays out: the peek must not guess it.
    """

    table: dict[str, dict[str, Any]] = {}
    plain = fn.args.posonlyargs + fn.args.args
    missing = len(plain) - len(fn.args.defaults)
    for index, arg in enumerate(plain):
        if arg.annotation is not None:
            table[arg.arg] = _peek_annotation(arg.annotation)
        elif index >= missing:
            default = lowerer._infer_type_of(fn.args.defaults[index - missing])
            if default is not None and tacc(default, "kind") not in {"none", "func"}:
                table[arg.arg] = default
    for arg, default_node in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True):
        if arg.annotation is not None:
            table[arg.arg] = _peek_annotation(arg.annotation)
        elif default_node is not None:
            default = lowerer._infer_type_of(default_node)
            if default is not None and tacc(default, "kind") not in {"none", "func"}:
                table[arg.arg] = default
    return table


def _peek_annotation(node: ast.AST) -> dict[str, Any]:
    """The IR type of one parameter annotation, read structurally.

    Only the forms a returned expression can be checked against matter:
    the scalar kinds, list[T], dict[K, V], set[T] and tuple[...] over the
    same forms. Anything else (a class name the peek cannot resolve, a
    typing form) returns a poison type the returned expression never
    equals, so the peek refuses and the fence stands: never a guess.
    """

    if isinstance(node, ast.Name):
        if node.id in {"int", "float", "bool", "str", "bytes"}:
            return {"kind": node.id}
        if node.id == "dict":
            # The bare container names peek as the same `any`-slot shape the
            # real annotation pass gives them (issue #483); a read the peek
            # cannot prove still refuses downstream.
            return {"kind": "dict", "key": {"kind": "str"}, "value": {"kind": "any"}}
        if node.id in {"list", "set"}:
            out: dict[str, Any] = {"kind": "list", "elem": {"kind": "any"}}
            if node.id == "set":
                tset(out, "set", True)
            return out
    if isinstance(node, ast.Constant) and node.value is None:
        return {"kind": "none"}
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        elem = _peek_annotation(node.slice) if not isinstance(node.slice, ast.Tuple) else None
        if node.value.id == "list" and elem is not None:
            return {"kind": "list", "elem": elem}
        if node.value.id == "set" and elem is not None and tacc(elem, "kind") in {"int", "str"}:
            return {"kind": "list", "elem": elem, "set": True}
        if node.value.id == "dict" and isinstance(node.slice, ast.Tuple) and len(node.slice.elts) == 2:
            key = _peek_annotation(node.slice.elts[0])
            value = _peek_annotation(node.slice.elts[1])
            if tacc(key, "kind") in {"int", "str"}:
                return {"kind": "dict", "key": key, "value": value}
        if node.value.id == "tuple":
            # A fixed-arity tuple lowers as a synthetic class keyed by its
            # field types; the peek has no class table to build one in, so
            # a tuple parameter refuses the peek rather than approximate.
            return {"kind": "__peek_unresolved__"}
    return {"kind": "__peek_unresolved__"}


def _dotted(node: ast.Attribute) -> str:
    parts: list[str] = [node.attr]
    cur: ast.AST = node.value
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    parts.reverse()
    return ".".join(parts)


_CMP = {
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Eq: "==",
    ast.NotEq: "!=",
}
_SCALAR = {"int", "float", "str", "bytes"}
_TRUTHY = frozenset({"str", "bytes", "int", "list", "dict"})
# Issue #412: the `collections.abc` (and `typing`) abstract containers erase
# to the concrete container they describe. A read-only or mutable sequence is
# `list[T]`, a mapping is `dict[K, V]`, an abstract set is `set[T]`; the
# annotation decides the layout and nothing abstract reaches the IR.
_LIST_FORMS = frozenset({"List", "MutableSequence", "Collection"})
_DICT_FORMS = frozenset({"Dict", "Mapping", "MutableMapping"})
_SET_FORMS = frozenset({"Set", "AbstractSet", "MutableSet"})
# Issue #781: `dict[K, Any]` and `list[Any]` annotate as `any` elements; the
# container's shape (the key type, the element slots) is known, the value type
# is not, and every read proves it from a local source or fences with PS1107.
_UNRESOLVED_KIND = "any"
# Issue #483: the bare container names `list`, `dict` and `set` annotate as
# the container shape with `any` element slots. `tuple` stays out: a tuple's
# shape is its arity, and the bare name carries none.
_BARE_CONTAINER_NAMES = frozenset({"list", "dict", "set"})


_FUTURE_OK = frozenset(
    {
        "annotations",
        "generator_stop",
        "nested_scopes",
        "generators",
        "division",
        "absolute_import",
        "with_statement",
        "print_function",
        "unicode_literals",
    }
)


def _package_base(module_name: str, is_package: bool, level: int) -> list[str] | None:
    if level < 1 or not module_name:
        return None
    bits = module_name.split(".")
    if not is_package:
        bits = bits[:-1]
    drop = level - 1
    if drop > len(bits):
        return None
    return bits[: len(bits) - drop]


def _tuple_assign(
    dest: str, typ: dict[str, Any], elems: list[dict[str, Any]], span: dict[str, Any]
) -> list[dict[str, Any]]:
    made: dict[str, Any] = _ir.call(
        _ir.class_callee(dict_to_type(typ).name),
        [],
        dict_to_type(typ),
        _mk_span(span),
        "",
        "",
        -1,
    )
    stmts: list[dict[str, Any]] = [_assign(dest, made, span)]
    for index in range(len(elems)):
        elem = elems[index]
        stmts.append(
            _ir.setattr_stmt(
                _ir.name_expr(dest, dict_to_type(typ), _mk_span(span)),
                f"_{index}",
                dict_to_node(elem),
                _mk_span(span),
            )
        )
    return stmts


def _zero(typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    kind = _type_kind(typ)
    if kind == "int":
        return _const_int(0, span)
    if kind == "bool":
        return _const_bool(False, span)
    if kind == "float":
        return _ir.const_node(P_FLOAT, "0.0", dict_to_type(typ), _mk_span(span))
    if kind == "list":
        return _ir.list_lit([], dict_to_type(typ), _mk_span(span))
    if kind == "dict":
        return _ir.dict_lit([], dict_to_type(typ), _mk_span(span))
    if kind == "any":
        # The unresolved slot has no zero: `d: dict[str, Any]` with no
        # initializer starts as an empty dict under the container's own
        # annotation, never under the element slot, so this arm answers
        # only stray walks. An str zero keeps the const shape honest.
        out: dict[str, Any] = {}
        tset(out, "kind", "const")
        tset(out, "value", "")
        tset(out, "type", typ)
        tset(out, "span", span)
        return out
    if kind == "union":
        # The definite-assignment zero is the first canonical arm's zero
        # boxed into the cell. The arm order is sorted at annotation time,
        # so the otherwise-unobservable pre-bind is deterministic.
        arms = tget(typ, "arms") or []
        first = arms[0] if arms else {"kind": "int"}
        payload = _zero(first, span)
        payload_kind = _type_kind(first)
        symbol = {
            "none": "ps_union_new_none",
            "bool": "ps_union_new_bool",
            "int": "ps_union_new_int",
            "float": "ps_union_new_float",
            "str": "ps_union_new_str",
            "bytes": "ps_union_new_bytes",
        }.get(payload_kind, "ps_union_new_ptr")
        args = [] if payload_kind == "none" else [dict_to_node(payload)]
        return _ir.call(
            _ir.module_callee("builtins", "union.new"),
            [_ir.const_node(P_INT, "0", _ir.t_leaf("int"), _mk_span(span)), *args],
            dict_to_type(typ),
            _mk_span(span),
            symbol,
            "",
            -1,
        )
    if kind == "dynval":
        # The tagged dynamic value (issue #1226): the zero is the None arm
        # of the sum, so a fresh loop target starts as the null value. The
        # sum has no const spelling, so the zero is the runtime call that
        # builds the cell.
        return _ir.call(
            _ir.module_callee("builtins", "dyn.new"),
            [],
            dict_to_type(typ),
            _mk_span(span),
            "ps_dyn_new_none",
            "",
            -1,
        )
    if kind == "class":
        # Fresh for-targets of a synthetic tuple class start as a zeroed
        # instance (ps_alloc calloc); the loop step then rebinding every field.
        return _ir.call(
            _ir.class_callee(dict_to_type(typ).name),
            [],
            dict_to_type(typ),
            _mk_span(span),
            "",
            "",
            -1,
        )
    if kind == "exc":
        # The definite-assignment zero for a fresh loop target: an empty
        # record, unobservable in a conforming program (the loop rebinds
        # before any read) and never a crash if a zero-trip read escapes.
        return _ir.excmake("Exception", _mk_span(span), tacc(EXCEPTIONS, "Exception"), None, dict_to_type(typ))
    return _ir.const_node(P_STR, "", dict_to_type(typ), _mk_span(span))


def _attr(value: dict[str, Any], name: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.attr(name, dict_to_type(typ), dict_to_node(value), _mk_span(span))


def _item(value: dict[str, Any], index: dict[str, Any], typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _ir.subscript(dict_to_node(value), dict_to_node(index), dict_to_type(typ), _mk_span(span))


def _const_str(value: str, span: dict[str, Any]) -> dict[str, Any]:
    # 190k constructions in the 48k-literal table compile: the direct dict
    # shape skips the typed round-trip, which re-serializes key for key.
    return {"kind": "const", "value": value, "type": {"kind": "str"}, "span": span}


def _const_float(value: float, span: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    tset(out, "kind", "const")
    tset(out, "value", repr(value))
    tset(out, "type", {"kind": "float"})
    tset(out, "span", span)
    return out


def _const_bytes(value: bytes, span: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "const", "value": value.decode("latin1"), "type": {"kind": "bytes"}, "span": span}


_MISSING: dict[str, Any] = {}


def _raw_const(value: dict[str, Any] | None) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, list)):
        return _MISSING
    if tget(value, "kind") != "const":
        return _MISSING
    typ = tget(tget(value, "type", {}), "kind")
    val = tget(value, "value")
    if typ == "int":
        return int(val)
    if typ == "float":
        return float(val)
    if typ == "bool":
        return bool(val)
    if typ == "str":
        return str(val)
    if typ == "bytes":
        return val.encode("latin1") if isinstance(val, str) else bytes(val)
    if typ == "none":
        return None
    return _MISSING


def _make_const(val: Any, span: dict[str, Any]) -> dict[str, Any] | None:
    if isinstance(val, bool):
        return _const_bool(val, span)
    if isinstance(val, int):
        return _const_int(val, span)
    if isinstance(val, float):
        return _const_float(val, span)
    if isinstance(val, str):
        return _const_str(val, span)
    if isinstance(val, bytes):
        return _const_bytes(val, span)
    if val is None:
        return _const_none(span)
    return None


def _raise_value(message: dict[str, Any] | None, span: dict[str, Any]) -> dict[str, Any]:
    return _ir.raise_stmt("ValueError", _mk_span(span), -1, dict_to_node(message))


def _is_none_expr(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _empty_display_text(node: ast.expr) -> str | None:
    """The exact `repr` text of a literal empty container display.

    An empty display evaluates no element expressions, so operations whose
    answer does not inspect elements can fold it without choosing an element
    type. `set()` is a call in source, not a display; the set row is here
    only for completeness of the AST shape.
    """

    if isinstance(node, ast.List) and not node.elts:
        return "[]"
    if isinstance(node, ast.Dict) and not node.keys:
        return "{}"
    if isinstance(node, ast.Set) and not node.elts:
        return "set()"
    return None


def _declared_globals(body: list[ast.stmt]) -> set[str]:
    names: set[str] = set()
    for stmt in body:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Global):
                names.update(node.names)
    return names


def global_after_use_violation(body: list[ast.stmt]) -> tuple[str, ast.Global, str] | None:
    """The first `global` declaration CPython rejects as a SyntaxError (#1871).

    CPython refuses `global x` when the name was assigned or used earlier in
    the same scope ("name 'x' is assigned to/used prior to global
    declaration"). The native pipeline resolved the name statically instead,
    silently diverging. The scan walks the body in source order; nested
    function, lambda, class and comprehension bodies are their own scopes
    under CPython's symtable, so only their enclosing-evaluated parts count:
    decorators, defaults, bases and the outermost comprehension iterable.
    """
    seen_store: set[str] = set()
    seen_load: set[str] = set()
    violation: tuple[str, ast.Global, str] | None = None

    def scan(node: ast.AST) -> None:
        nonlocal violation
        if violation is not None or isinstance(node, (str, int, bytes)):
            return
        if isinstance(node, ast.Global):
            for name in node.names:
                if name in seen_store:
                    violation = (name, node, "assigned to before global declaration")
                    return
                if name in seen_load:
                    violation = (name, node, "used prior to global declaration")
                    return
            return
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                seen_store.add(node.id)
            else:
                seen_load.add(node.id)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            seen_store.add(node.name)
            for dec in node.decorator_list:
                scan(dec)
            scan(node.args)
            return
        if isinstance(node, ast.ClassDef):
            seen_store.add(node.name)
            for dec in node.decorator_list:
                scan(dec)
            for base in node.bases:
                scan(base)
            for keyword in node.keywords:
                scan(keyword.value)
            return
        if isinstance(node, ast.Lambda):
            scan(node.args)
            return
        if isinstance(node, ast.arguments):
            for default in node.defaults:
                scan(default)
            for default in node.kw_defaults:
                if default is not None:
                    scan(default)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            if node.generators:
                scan(node.generators[0].iter)
            return
        for child in ast.iter_child_nodes(node):
            scan(child)
            if violation is not None:
                return

    for stmt in body:
        scan(stmt)
        if violation is not None:
            break
    return violation


def _body_bound_names(stmt: ast.stmt) -> set[str]:
    """The names a function or class body binds itself.

    A parameter, a local assignment, an import or a nested `def`/`class`
    binds the name inside the body, so the name is not a read of the
    module-level global of the same name. A name the body declares
    `global` is not bound: it keeps reading the module global.
    """
    bound: set[str] = set()
    globals_: set[str] = set()
    args = getattr(stmt, "args", None)
    if args is not None:
        for group in (args.posonlyargs, args.args, args.kwonlyargs):
            bound.update(arg.arg for arg in group)
        for extra in (args.vararg, args.kwarg):
            if extra is not None:
                bound.add(extra.arg)
    for node in ast.walk(stmt):
        if isinstance(node, ast.Global):
            globals_.update(node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bound.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bound.add(alias.asname or alias.name.split(".", 1)[0])
    return bound - globals_


def _has_typevar(typ: dict[str, Any]) -> bool:
    """True when a type carries a `{"kind": "typevar"}` placeholder."""
    if _type_kind(typ) == "typevar":
        return True
    for key in ("elem", "key", "value", "return"):
        inner = _dict_field(typ, key)
        if inner is not None and _has_typevar(inner):
            return True
    for field in _list_field(typ, "tuple_template"):
        if field is not None and not isinstance(field, (str, int, bool, list)) and _has_typevar(field):
            return True
    return any(
        param is not None and not isinstance(param, (str, int, bool, list)) and _has_typevar(param)
        for param in _list_field(typ, "params")
    )


def _sig_typevars(types: list[dict[str, Any]]) -> list[str]:
    """TypeVar names appearing in `types`, first-appearance order."""
    found: list[str] = []

    def walk(typ: dict[str, Any]) -> None:
        if _type_kind(typ) == "typevar":
            name: str = tacc(typ, "name")
            if name not in found:
                found.append(name)
            return
        for key in ("elem", "key", "value", "return"):
            inner = _dict_field(typ, key)
            if inner is not None:
                walk(inner)
        for field in _list_field(typ, "tuple_template"):
            if field is not None and not isinstance(field, (str, int, bool, list)):
                walk(field)
        for param in _list_field(typ, "params"):
            if param is not None and not isinstance(param, (str, int, bool, list)):
                walk(param)

    for typ in types:
        walk(typ)
    return found


def _subst_type(typ: dict[str, Any], mapping: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Replace `{"kind": "typevar"}` placeholders by the mapped concrete type."""
    kind = _type_kind(typ)
    if kind == "typevar":
        name: str = tacc(typ, "name")
        return mapping.get(name, typ)
    tail_elem = _dict_field(typ, "elem")
    template = _list_field(typ, "tuple_template")
    if kind not in {"list", "dict", "func"} and tail_elem is None and not template:
        return typ
    out: dict[str, Any] = {}
    tupdate(out, typ)
    if kind == "list":
        tset(out, "elem", _subst_type(tacc(typ, "elem"), mapping))
    elif kind == "dict":
        tset(out, "key", _subst_type(tacc(typ, "key"), mapping))
        tset(out, "value", _subst_type(tacc(typ, "value"), mapping))
    elif kind == "func":
        params: list[dict[str, Any]] = tacc(typ, "params")
        tset(out, "params", [_subst_type(param, mapping) for param in params])
        tset(out, "return", _subst_type(tacc(typ, "return"), mapping))
    elif template:
        # The tuple template carries its substituted fields; `_concrete_opt`
        # re-forms the concrete tuple class once every field is bound.
        tset(out, "tuple_template", [_subst_type(field, mapping) for field in template])
    elif tget(typ, "iterator_template") is not None:
        # The `Iterator[T]` template (issue #1432): `_concrete_opt` re-forms
        # the concrete cursor class once the element is bound.
        tset(out, "elem", _subst_type(tail_elem, mapping))
    elif tail_elem is not None:
        tset(out, "elem", _subst_type(tail_elem, mapping))
    return out


def _any_accepts(want: dict[str, Any], got: dict[str, Any]) -> bool:
    """An `any` slot (an Any container's value, issue #781) accepts every
    concrete value; the read site proves the value's type on its own."""
    return _any_contains(want) and not _any_contains(got)


def _any_contains(typ: dict[str, Any]) -> bool:
    """True when a type carries the `any` unresolved slot (issue #781)."""
    if _maybe_type_kind(typ) == "any":
        return True
    for key in ("elem", "key", "value", "return"):
        inner = _dict_field(typ, key)
        if inner is not None and _any_contains(inner):
            return True
    return any(isinstance(param, dict) and _any_contains(param) for param in _list_field(typ, "params"))


def _type_checking_guard(test: ast.expr) -> bool:
    """True for the conventional false-at-runtime `TYPE_CHECKING` guard."""

    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def _negated_type_checking_guard(test: ast.expr) -> bool:
    return isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and _type_checking_guard(test.operand)
