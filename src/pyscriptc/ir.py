"""JSON IR for the spike subset.

The schema is Python's, not scriptc's. `int` is a Python int (stored as a
decimal string so JSON cannot round it). JavaScript kinds such as `f64` and
`nullT` are rejected.

`IR_VERSION` stamps the compiler-to-runtime ABI. Version 2 is the str-model
payload: `%ps.str` carries `{ i64, ptr, i64, i32 }` (byte length, data
pointer, code-point count, flags) instead of `{ i64, ptr }` (epic #472, S1
#473). The validator refuses any other stamp, so a module lowered by the
old shape cannot reach the new emitter.
"""

from __future__ import annotations

import sys
from typing import Any

from pyscriptc.errors import IRError, VersionError
from pyscriptc.tacc import tacc, tget, thas

IR_VERSION = 2
SUBSET = "gates-v1"

TYPE_KINDS = {
    "int",
    "float",
    "bool",
    "none",
    "str",
    "bytes",
    "list",
    "dict",
    "class",
    "exc",
    "unknown",
    "func",
    "any",
    "buffer",
    "bytearray",
    "dynval",
    "union",
    "iter",
}
# The element kinds a buffer may carry (issue #372): flat numeric arrays
# only. Multi-dimensional shapes are ndarray surface over one flat buffer,
# not nested IR types.
BUFFER_ELEM_KINDS = {"int", "float"}
# The unresolved value slot of an Any container (issue #781): the container's
# shape is known, the value type is not, and the read site proves it.
ANY_KIND = "any"
# The tagged dynamic value (issue #1226): the sum of the lowered shapes
# (None, bool, int, float, str, list, dict) in one heap cell. `object`
# erases to it; `Any` keeps the unresolved slot above. The name is
# `dynval` and not `dyn` because `dyn` is in FORBIDDEN_KINDS: it is
# scriptc's JavaScript dynamic type, and the deny-list must keep failing
# a reused scriptc node closed.
DYN_KIND = "dynval"
EXPR_KINDS = {
    "name",
    "const",
    "unary",
    "binary",
    "compare",
    "call",
    "list",
    "dict",
    "subscript",
    "attr",
    "cast",
    "contains",
    "closure",
    "tuple-const",
    "excmake",
}
STMT_KINDS = {"assign", "if", "while", "return", "expr", "pass", "setitem", "setattr", "try", "raise"}
# Kinds that would import a JavaScript object model. Named so a reused
# scriptc node fails closed instead of being misread.
FORBIDDEN_KINDS = {
    "f64",
    "bigint",
    "nullT",
    "undefinedT",
    "jsval",
    "dyn",
    "map",
    "array",
    "httpReq",
    "promise",
    "date",
}

I64_MIN = -9223372036854775808
I64_MAX = 9223372036854775807


def target_cpython() -> str:
    """The declared target CPython version."""
    from pyscriptc.target import TARGET_CPYTHON

    return TARGET_CPYTHON


def target_minor() -> str:
    """The declared target CPython minor."""
    from pyscriptc.target import TARGET_MINOR

    return TARGET_MINOR


HOST_FLOOR = "3.11"


def running_version() -> str:
    """The running interpreter's CPython version, no gate."""
    return sys.version.split()[0]


def running_minor() -> str:
    """The running interpreter's CPython minor (`3.14`)."""
    return ".".join(running_version().split(".")[:2])


def cpython_version() -> str:
    """The running interpreter's CPython version, checked against the host floor.

    The tool host may be 3.11 through 3.15 (the floor lives in `pyproject.toml`
    and CI proves it); the emitted program's semantics target `target.json`'s
    CPython regardless of the host, so this is a floor check, not an equality
    gate on the declared target.
    """
    running = running_version()
    major, minor = (int(part) for part in running.split(".")[:2])
    floor_major, floor_minor = (int(part) for part in HOST_FLOOR.split("."))
    if (major, minor) < (floor_major, floor_minor):
        raise VersionError(f"this process is CPython {running}; pyscriptc requires CPython {HOST_FLOOR} or later")
    return running


def zdi_variants() -> dict[str, int]:
    """The ps_raise_zdi variant numbers for the target CPython.

    CPython 3.13 and earlier name the operation in a ZeroDivisionError
    ("integer division or modulo by zero"); 3.14 unified every division
    into "division by zero". The compiled binary has to agree with the
    interpreter that oracles the same source, and that oracle is the pinned
    target interpreter (`target.json`), not whichever interpreter happens to
    run the compiler: a 3.11 host still emits a program whose
    ZeroDivisionError wording matches the 3.14 oracle.
    """

    major, minor = target_minor().split(".")[:2]
    if int(major) > 3 or (int(major) == 3 and int(minor) >= 14):
        return {"idiv": 7, "imod": 7, "fdiv": 7, "fmod": 7, "ffloordiv": 7, "fpow": 8}
    return {"idiv": 1, "imod": 2, "fdiv": 3, "fmod": 5, "ffloordiv": 4, "fpow": 6}


def type_key(typ: dict[str, Any]) -> str:
    key = _type_key_shaped(typ)
    mark = tget(typ, "phantom")
    return f"{key}#{mark}" if mark else key


def _type_key_shaped(typ: dict[str, Any]) -> str:
    kind = _kind(typ)
    if kind == "list":
        if not thas(typ, "elem"):
            # An accumulated list whose element is still unknown (a bare
            # `[]` before the first append): key on the shape alone.
            return "list[?]"
        head = "set" if tget(typ, "set") else "list"
        return f"{head}[{type_key(tacc(typ, 'elem'))}]"
    if kind == "buffer":
        if not thas(typ, "elem"):
            return "buffer[?]"
        return f"buffer[{type_key(tacc(typ, 'elem'))}]"
    if kind == "dict":
        if not thas(typ, "key") or not thas(typ, "value"):
            # A bare `dict` shape (the isinstance want record carries no
            # parameters): key on the shape alone, like `list[?]`.
            return "dict[?]"
        return f"dict[{type_key(tacc(typ, 'key'))}, {type_key(tacc(typ, 'value'))}]"
    if kind == "class":
        if thas(typ, "elem"):
            return f"{tacc(typ, 'name')}[{type_key(tacc(typ, 'elem'))}]"
        return str(tacc(typ, "name"))
    if kind == "func":
        args = ", ".join(type_key(param) for param in tacc(typ, "params"))
        return f"({args}) -> {type_key(tacc(typ, 'return'))}"
    if kind == "any":
        # The unresolved slot matches only itself: an `any` value never
        # type-equal-checks against a concrete type.
        return "any"
    if kind == "dynval":
        # The tagged dynamic value (issue #1226): one kind, one spelling.
        # It matches only itself: a dynamic value is never type-equal to a
        # concrete type, the same rule the unresolved slot follows.
        return "dynval"
    if kind == "union":
        # A mixed/scalar tagged union: the arm list is the type, so the key
        # is order-insensitive exactly like the annotation former's sort.
        arms = sorted(type_key(arm) for arm in typ.get("arms", []))
        return "union[" + ", ".join(arms) + "]"
    return str(kind)


def types_equal(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return type_key(a) == type_key(b)


def _kind(typ: dict[str, Any]) -> str:
    """The kind tag of a type record.

    Every type dispatch reads the record through this accessor instead of
    the raw dict key.
    """
    kind: str = tacc(typ, "kind")
    return kind


def _node_kind(node: dict[str, Any]) -> str:
    """The kind tag of a typed IR node (assign, expr, raise, ...).

    Statement and expression dispatch reads the node through this accessor
    instead of the raw dict key.
    """
    kind: str = tacc(node, "kind")
    return kind


def _maybe_node_kind(node: dict[str, Any]) -> str | None:
    """The kind tag of a typed IR node, or None when the node carries no kind.

    Optional-shape dispatch reads the node through this accessor instead of
    the raw dict key.
    """
    if not thas(node, "kind"):
        return None
    kind = tacc(node, "kind")
    return kind if isinstance(kind, str) else None


def _node_type_kind(node: dict[str, Any]) -> str:
    """The kind tag of the type record a typed IR node carries."""
    typ: dict[str, Any] = tacc(node, "type")
    return _kind(typ)


def fits_i64(value: int) -> bool:
    return I64_MIN <= value <= I64_MAX


def _reject_forbidden(kind: str, where: str) -> None:
    if kind in FORBIDDEN_KINDS:
        raise IRError(f"{where}: kind {kind!r} is a JavaScript/scriptc type and is not in {SUBSET}")


def _nodeish(value: Any) -> bool:
    """A dict-IR node or the typed record spelling one (post-migration both)."""
    return isinstance(value, dict) or hasattr(value, "__dataclass_fields__")


def validate_type(typ: Any, where: str) -> None:
    if not isinstance(typ, dict) and not hasattr(typ, "__dataclass_fields__"):
        raise IRError(f"{where}: type must be an object with kind")
    if not thas(typ, "kind"):
        raise IRError(f"{where}: type must be an object with kind")
    kind = _kind(typ)
    _reject_forbidden(kind, where)
    if kind not in TYPE_KINDS:
        raise IRError(f"{where}: unknown type kind {kind!r}")
    if kind == "buffer":
        if not thas(typ, "elem"):
            raise IRError(f"{where}: buffer type needs elem")
        elem = tacc(typ, "elem")
        elem_kind = _kind(elem) if isinstance(elem, dict) or hasattr(elem, "__dataclass_fields__") else None
        if elem_kind not in BUFFER_ELEM_KINDS:
            raise IRError(f"{where}: buffer element must be one of {sorted(BUFFER_ELEM_KINDS)}, got {elem_kind!r}")
        validate_type(elem, f"{where}.elem")
    elif kind == "list":
        if not thas(typ, "elem"):
            raise IRError(f"{where}: list type needs elem")
        validate_type(tacc(typ, "elem"), f"{where}.elem")
    elif kind == "dict":
        if not thas(typ, "key") or not thas(typ, "value"):
            raise IRError(f"{where}: dict type needs key and value")
        validate_type(tacc(typ, "key"), f"{where}.key")
        validate_type(tacc(typ, "value"), f"{where}.value")
    elif kind == "class":
        if not isinstance(tget(typ, "name"), str):
            raise IRError(f"{where}: class type needs a name")
        if thas(typ, "elem"):
            validate_type(tacc(typ, "elem"), f"{where}.elem")
    elif kind == "func":
        params = tget(typ, "params")
        if not isinstance(params, list):
            raise IRError(f"{where}: func type needs params")
        for i, param in enumerate(params):
            validate_type(param, f"{where}.params[{i}]")
        validate_type(tget(typ, "return"), f"{where}.return")


def validate_expr(expr: Any, where: str) -> None:
    if not _nodeish(expr) or not thas(expr, "kind"):
        raise IRError(f"{where}: expression must be an object with kind")
    kind = _node_kind(expr)
    _reject_forbidden(kind, where)
    if kind not in EXPR_KINDS:
        raise IRError(f"{where}: unknown expression kind {kind!r}")
    validate_type(tget(expr, "type"), f"{where}.type")
    if not thas(expr, "span"):
        raise IRError(f"{where}: expression needs a span")
    if kind == "name":
        if not isinstance(tget(expr, "id"), str):
            raise IRError(f"{where}: name needs id")
    elif kind == "const":
        if not thas(expr, "value"):
            raise IRError(f"{where}: const needs value")
    elif kind == "unary":
        if tget(expr, "op") not in {"-", "not", "~"}:
            raise IRError(f"{where}: unsupported unary op")
        validate_expr(tget(expr, "operand"), f"{where}.operand")
    elif kind == "binary":
        if tget(expr, "op") not in {"+", "-", "*", "//", "//nz", "/", "%", "%nz", "&", "|", "^", "<<", ">>", "**"}:
            raise IRError(f"{where}: unsupported binary op")
        validate_expr(tget(expr, "left"), f"{where}.left")
        validate_expr(tget(expr, "right"), f"{where}.right")
    elif kind == "compare":
        if tget(expr, "op") not in {"<", "<=", ">", ">=", "==", "!=", "is", "is not"}:
            raise IRError(f"{where}: unsupported compare")
        validate_expr(tget(expr, "left"), f"{where}.left")
        validate_expr(tget(expr, "right"), f"{where}.right")
    elif kind == "call":
        _validate_callee(tget(expr, "callee"), where)
        args = tget(expr, "args")
        if not isinstance(args, list):
            raise IRError(f"{where}: call needs args")
        for i, arg in enumerate(args):
            validate_expr(arg, f"{where}.args[{i}]")
    elif kind == "tuple-const":
        elems = tget(expr, "elems")
        if not isinstance(elems, list):
            raise IRError(f"{where}: tuple-const needs elems")
        for i, elem in enumerate(elems):
            validate_expr(elem, f"{where}.elems[{i}]")
    elif kind == "list":
        elems = tget(expr, "elems")
        if not isinstance(elems, list):
            raise IRError(f"{where}: list needs elems")
        for i, elem in enumerate(elems):
            validate_expr(elem, f"{where}.elems[{i}]")
    elif kind == "dict":
        pairs = tget(expr, "pairs")
        if not isinstance(pairs, list):
            raise IRError(f"{where}: dict needs pairs")
        for i, pair in enumerate(pairs):
            if not _nodeish(pair):
                raise IRError(f"{where}.pairs[{i}] must be an object")
            validate_expr(tget(pair, "key"), f"{where}.pairs[{i}].key")
            validate_expr(tget(pair, "value"), f"{where}.pairs[{i}].value")
    elif kind == "subscript":
        validate_expr(tget(expr, "value"), f"{where}.value")
        validate_expr(tget(expr, "index"), f"{where}.index")
    elif kind == "attr":
        validate_expr(tget(expr, "value"), f"{where}.value")
        if not isinstance(tget(expr, "name"), str):
            raise IRError(f"{where}: attr needs a name")
    elif kind == "cast":
        if tget(expr, "op") != "int_to_float":
            raise IRError(f"{where}: unsupported cast")
        validate_expr(tget(expr, "value"), f"{where}.value")
    elif kind == "excmake":
        if not isinstance(tget(expr, "exc"), str):
            raise IRError(f"{where}: excmake needs an exception name")
        message = tget(expr, "message")
        if message is not None:
            validate_expr(message, f"{where}.message")
        payload = tget(expr, "payload")
        if payload is not None:
            validate_expr(payload, f"{where}.payload")
    elif kind == "contains":
        validate_expr(tget(expr, "hay"), f"{where}.hay")
        validate_expr(tget(expr, "needle"), f"{where}.needle")
        if not isinstance(tget(expr, "negated"), bool):
            raise IRError(f"{where}: contains needs negated")
    elif kind == "closure":
        if not isinstance(tget(expr, "name"), str) or not _dotted_identifier(tacc(expr, "name")):
            raise IRError(f"{where}: closure needs a function name")
        if _node_type_kind(expr) != "func":
            raise IRError(f"{where}: closure type must be func")
        env = tget(expr, "env")
        if not isinstance(env, list):
            raise IRError(f"{where}: closure needs an env list")
        for i, item in enumerate(env):
            if not _nodeish(item):
                raise IRError(f"{where}.env[{i}] needs a name or an init")
            if isinstance(tget(item, "name"), str):
                pass
            elif tget(item, "init") is not None:
                validate_expr(tacc(item, "init"), f"{where}.env[{i}].init")
            else:
                raise IRError(f"{where}.env[{i}] needs a name or an init")
            validate_type(tget(item, "type"), f"{where}.env[{i}].type")
        stub = tget(expr, "stub")
        if stub is not None:
            if not _nodeish(stub):
                raise IRError(f"{where}: closure stub must be an object")
            for i, typ in enumerate(tget(stub, "bound", [])):
                validate_type(typ, f"{where}.stub.bound[{i}]")
            for i, typ in enumerate(tget(stub, "params", [])):
                validate_type(typ, f"{where}.stub.params[{i}]")
            validate_type(tget(stub, "return"), f"{where}.stub.return")


def validate_stmt(stmt: Any, where: str) -> None:
    if not _nodeish(stmt) or not thas(stmt, "kind"):
        raise IRError(f"{where}: statement must be an object with kind")
    kind = _node_kind(stmt)
    _reject_forbidden(kind, where)
    if kind not in STMT_KINDS:
        raise IRError(f"{where}: unknown statement kind {kind!r}")
    if not thas(stmt, "span"):
        raise IRError(f"{where}: statement needs a span")
    if kind == "assign":
        if not isinstance(tget(stmt, "target"), str):
            raise IRError(f"{where}: assign needs a target name")
        validate_expr(tget(stmt, "value"), f"{where}.value")
    elif kind == "if":
        validate_expr(tget(stmt, "cond"), f"{where}.cond")
        _validate_body(tget(stmt, "then"), f"{where}.then")
        _validate_body(tget(stmt, "else"), f"{where}.else")
    elif kind == "while":
        validate_expr(tget(stmt, "cond"), f"{where}.cond")
        _validate_body(tget(stmt, "body"), f"{where}.body")
    elif kind == "return":
        validate_expr(tget(stmt, "value"), f"{where}.value")
    elif kind == "expr":
        validate_expr(tget(stmt, "expr"), f"{where}.expr")
    elif kind == "pass":
        return
    elif kind == "setitem":
        validate_expr(tget(stmt, "container"), f"{where}.container")
        validate_expr(tget(stmt, "index"), f"{where}.index")
        validate_expr(tget(stmt, "value"), f"{where}.value")
    elif kind == "setattr":
        validate_expr(tget(stmt, "object"), f"{where}.object")
        if not isinstance(tget(stmt, "name"), str):
            raise IRError(f"{where}: setattr needs a name")
        validate_expr(tget(stmt, "value"), f"{where}.value")
    elif kind == "raise":
        if not isinstance(tget(stmt, "exc"), str):
            raise IRError(f"{where}: raise needs an exception name")
        message = tget(stmt, "message")
        if message is not None:
            validate_expr(message, f"{where}.message")
        cause = tget(stmt, "cause")
        if cause is not None:
            if not _nodeish(cause) or _maybe_node_kind(cause) not in {"name", "excmake"}:
                raise IRError(f"{where}: raise cause must be a name or excmake")
            if _node_kind(cause) == "name":
                validate_expr(cause, f"{where}.cause")
            else:
                if not isinstance(tget(cause, "exc"), str):
                    raise IRError(f"{where}.cause: excmake needs an exception name")
                if tget(cause, "message") is not None:
                    validate_expr(tacc(cause, "message"), f"{where}.cause.message")
        payload = tget(stmt, "payload")
        if payload is not None:
            # The user exception's instance record: the raise site builds the
            # class instance (running its `__init__`) and the runtime carries
            # the record as the exception payload (issue #448).
            validate_expr(payload, f"{where}.payload")
        if tget(stmt, "reraise") is not None and not isinstance(tget(stmt, "reraise"), bool):
            raise IRError(f"{where}: raise reraise must be a bool")
        if tget(stmt, "excslot") is not None and not isinstance(tget(stmt, "excslot"), str):
            raise IRError(f"{where}: raise excslot must be a local name")
    elif kind == "try":
        _validate_body(tget(stmt, "body"), f"{where}.body")
        handlers = tget(stmt, "handlers")
        if not isinstance(handlers, list) or (not handlers and not tget(stmt, "finalbody")):
            raise IRError(f"{where}: try needs handlers or finally")
        for i, handler in enumerate(handlers):
            if not _nodeish(handler) or not isinstance(tget(handler, "exc"), list):
                raise IRError(f"{where}.handlers[{i}] needs exc names")
            for key in ("bind", "excslot"):
                if tget(handler, key) is not None and not isinstance(tget(handler, key), str):
                    raise IRError(f"{where}.handlers[{i}]: {key} must be a name")
            if tget(handler, "bare") is not None and not isinstance(tget(handler, "bare"), bool):
                raise IRError(f"{where}.handlers[{i}]: bare must be a bool")
            _validate_body(tget(handler, "body"), f"{where}.handlers[{i}].body")
        for key in ("orelse", "finalbody"):
            if thas(stmt, key):
                _validate_body(tget(stmt, key), f"{where}.{key}")
        for flag in ("brk", "cont"):
            if tget(stmt, flag) is not None and not isinstance(tget(stmt, flag), str):
                raise IRError(f"{where}: try {flag} must be a flag name")


def _validate_callee(callee: Any, where: str) -> None:
    if not _nodeish(callee):
        raise IRError(f"{where}: call callee must be an object")
    node: dict[str, Any] = callee
    kind = _maybe_node_kind(node)
    if kind in {"function", "builtin", "class"}:
        if not isinstance(tget(node, "name"), str):
            raise IRError(f"{where}: call callee needs a name")
        return
    if kind == "module":
        if not isinstance(tget(node, "module"), str) or not isinstance(tget(node, "name"), str):
            raise IRError(f"{where}: module callee needs module and name")
        return
    if kind == "method":
        if tget(node, "receiver") not in {"str", "bytes", "int", "float"} or not isinstance(tget(node, "name"), str):
            raise IRError(f"{where}: method callee needs a str, bytes or scalar receiver and a name")
        return
    if kind == "value":
        validate_expr(tget(node, "target"), f"{where}.callee")
        return
    raise IRError(f"{where}: call callee must be function, builtin, module, method, or class")


def _validate_body(body: Any, where: str) -> None:
    if not isinstance(body, list):
        raise IRError(f"{where}: body must be a list")
    for i, stmt in enumerate(body):
        validate_stmt(stmt, f"{where}[{i}]")


def validate_module(module: Any) -> None:
    if not isinstance(module, dict):
        raise IRError("module must be an object")
    if tget(module, "irVersion") != IR_VERSION:
        raise IRError(f"irVersion must be {IR_VERSION}")
    if tget(module, "subset") != SUBSET:
        raise IRError(f"subset must be {SUBSET!r}")
    if not isinstance(tget(module, "cpython"), str):
        raise IRError("cpython version string is required")
    if not isinstance(tget(module, "sourceFile"), str):
        raise IRError("sourceFile is required")
    functions = tget(module, "functions")
    if not isinstance(functions, list):
        raise IRError("functions must be a list")
    names: set[str] = set()
    for i, fn in enumerate(functions):
        if not isinstance(fn, dict):
            raise IRError(f"functions[{i}] must be an object")
        name = tget(fn, "name")
        if not isinstance(name, str) or not _dotted_identifier(name):
            raise IRError(f"functions[{i}] needs an identifier name")
        if name in names:
            raise IRError(f"duplicate function {name}")
        names.add(name)
        validate_type(tget(fn, "returnType"), f"{name}.returnType")
        params = tget(fn, "params")
        if not isinstance(params, list):
            raise IRError(f"{name}: params must be a list")
        for j, param in enumerate(params):
            if not isinstance(param, dict) or not isinstance(tget(param, "name"), str):
                raise IRError(f"{name}.params[{j}] needs a name")
            validate_type(tget(param, "type"), f"{name}.params[{j}].type")
        locals_ = tget(fn, "locals")
        if not isinstance(locals_, list):
            raise IRError(f"{name}: locals must be a list")
        for j, local in enumerate(locals_):
            if not isinstance(local, dict) or not isinstance(tget(local, "name"), str):
                raise IRError(f"{name}.locals[{j}] needs a name")
            validate_type(tget(local, "type"), f"{name}.locals[{j}].type")
        env = tget(fn, "env")
        if env is not None:
            if not isinstance(env, list):
                raise IRError(f"{name}: env must be a list")
            for j, item in enumerate(env):
                if not isinstance(item, dict) or not isinstance(tget(item, "name"), str):
                    raise IRError(f"{name}.env[{j}] needs a name")
                validate_type(tget(item, "type"), f"{name}.env[{j}].type")
        boxed = tget(fn, "boxed")
        if boxed is not None:
            if not isinstance(boxed, list) or not all(isinstance(item, str) for item in boxed):
                raise IRError(f"{name}: boxed must be a list of names")
        _validate_body(tget(fn, "body"), f"{name}.body")
    classes = tget(module, "classes")
    if not isinstance(classes, list):
        raise IRError("classes must be a list")
    class_names: set[str] = set()
    for i, cls in enumerate(classes):
        if not isinstance(cls, dict) or not isinstance(cls.get("name"), str):
            raise IRError(f"classes[{i}] needs a name")
        if tacc(cls, "name") in class_names or tacc(cls, "name") in names:
            raise IRError(f"duplicate class {tacc(cls, 'name')}")
        class_names.add(tacc(cls, "name"))
        fields = cls.get("fields")
        if not isinstance(fields, list):
            raise IRError(f"{tacc(cls, 'name')}: fields must be a list")
        for j, field in enumerate(fields):
            if not isinstance(field, dict) or not isinstance(tget(field, "name"), str):
                raise IRError(f"{tacc(cls, 'name')}.fields[{j}] needs a name")
            validate_type(tget(field, "type"), f"{tacc(cls, 'name')}.fields[{j}].type")
        methods = cls.get("methods")
        if not isinstance(methods, list):
            raise IRError(f"{tacc(cls, 'name')}: methods must be a list")
        if cls.get("exception") is not None:
            if not isinstance(cls.get("exception"), bool):
                raise IRError(f"{tacc(cls, 'name')}: exception must be a bool")
            for key in ("exc_code", "exc_parent"):
                value = cls.get(key)
                if not isinstance(value, int) or isinstance(value, bool):
                    raise IRError(f"{tacc(cls, 'name')}: {key} must be an int")
        for j, method in enumerate(methods):
            if not isinstance(method, dict) or not isinstance(tget(method, "name"), str):
                raise IRError(f"{tacc(cls, 'name')}.methods[{j}] needs a name")
            label = f"{tacc(cls, 'name')}.{tacc(method, 'name')}"
            validate_type(tget(method, "returnType"), f"{label}.returnType")
            params = tget(method, "params")
            if not isinstance(params, list):
                raise IRError(f"{label}: params must be a list")
            for k, param in enumerate(params):
                if not isinstance(param, dict) or not isinstance(tget(param, "name"), str):
                    raise IRError(f"{label}.params[{k}] needs a name")
                validate_type(tget(param, "type"), f"{label}.params[{k}].type")
            locals_ = tget(method, "locals")
            if not isinstance(locals_, list):
                raise IRError(f"{label}: locals must be a list")
            _validate_body(tget(method, "body"), f"{label}.body")
    entry = tget(module, "entry")
    if functions and entry not in names:
        raise IRError("entry must name a function")
    if not functions and entry is not None:
        raise IRError("entry must be null when there are no functions")
    fences = tget(module, "fences", [])
    if not isinstance(fences, list):
        raise IRError("fences must be a list")
    for i, fence in enumerate(fences):
        if not isinstance(fence, dict) or not isinstance(tget(fence, "code"), str):
            raise IRError(f"fences[{i}] needs a code")
        if not thas(fence, "message") or not thas(fence, "span"):
            raise IRError(f"fences[{i}] needs a message and span")


def _dotted_identifier(name: str) -> bool:
    parts = name.split(".")
    return bool(parts) and all(part.isidentifier() for part in parts)


def assert_same_cpython(module: dict[str, Any]) -> None:
    """LLVM emission refuses an IR stamped by a different CPython minor than the emitter runs.

    The stamp records the interpreter that lowered the module and the emitter
    derives semantics (error wording, layout constants) from the one it runs
    in, so the two minors must agree. Re-lower on this interpreter instead of
    mixing IR across hosts. Target semantics stay the declared 3.14 target:
    `zdi_variants()` and the host-surface tables key off `target.json`, so a
    3.11-3.15 tool host emits the same program text a 3.14 host would (the
    corpus A/B on 3.11 and 3.15 proves it byte-identical modulo the stamp).
    """

    validate_module(module)
    running = cpython_version()
    stamped = tacc(module, "cpython")

    stamped_min = ".".join(stamped.split(".")[:2])
    running_min = ".".join(running.split(".")[:2])

    if stamped_min != running_min:
        raise VersionError(
            f"IR was lowered on CPython {stamped}, but this process is CPython {running}; "
            "re-lower on this interpreter before emitting LLVM"
        )
