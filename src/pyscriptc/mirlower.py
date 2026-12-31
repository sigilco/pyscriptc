"""HIR-to-MIR lowering for the R4 leaf slice.

The leaf slice covers pure scalar arithmetic: int/float/bool constants,
binary arithmetic and comparison on scalars, unary minus and `not`, names,
assignments, `return`, one-level `if` and `while` loops whose condition is
a scalar compare or bool and whose body is leaf statements plus `break`
and `continue` (no `while ... else`). Short-circuit `and`/`or`, the
ternary `a if c else b` and augmented assignment on scalar locals are
part of the slice: the IR desugars all three into temp assigns plus
one-level `if` statements (A6/A7), so the leaf handles them with the
existing block machinery and no new MIR op. It is the straight-line,
one-level-`if` and plain-`while` shape the byte-identity A/B runs
against; everything outside the slice stays on the direct path unchanged.

Three functions:

- `supported(fn)`: the slice test. A function is in the slice when every
  statement and expression is one the leaf handles; the module walker skips
  a function the slice does not cover, and the MIR lane falls back to the
  direct emitter for it. This keeps the strangler incremental: the slice
  grows, the fallback shrinks.

`while` loops admit `break` and `continue` in the body: the direct path
desugars both into flag assignments plus guards the slice already
lowers, so the lowerer only has to keep the block ids and label numbers
of nested control flow aligned with that path.
- `lower_function(fn)`: one IR function to a `MirFunction` built through
  `MirBuilder`, so construction invariants hold by construction.
- `lower_module(module)`: every in-slice function, as a `MirModule`. A
  module whose functions are all out of slice returns a module with an
  empty function list, which the emitter refuses.

Name-to-value mapping: every local (including parameters, which the IR
mirrors into `locals`) gets one value slot in `slots`, allocated in
`locals` order before the body walk, so slot ids are input-order stable.
Expression values are the operand ints of `mir.py` (a value id, or a
negative constant-pool reference).

The MIR lane emits `w` for ints and bools, `d` for floats; comparisons
produce `w` 0/1 values, the bool the branch op reads.

Self-host spell: the payload annotations use the `Dict[str, Any]` container
form with the read site annotating the element type, and the two helpers
the module used to import (`fits_i64`, `_ir_const_value`) are local,
spelled over the same values. The type tags and op ids come from
`pyscriptc.mir` through the one import below: `mir.py` owns the op spec,
and its constants ride the same import as the builder classes. Four
fences remain, one root: the `pyscriptc.mir` import itself is not in the
closed import table yet; decision 2026-11-02 admits it in R4 and drops
all four at once.

"""

from __future__ import annotations

from typing import Any, Dict

from pyscriptc._irnode import IrNode
from pyscriptc.mir import (
    MIR_ADDD,
    MIR_ADDW,
    MIR_ANDW,
    MIR_B,
    MIR_CEQD,
    MIR_CEQW,
    MIR_CGED,
    MIR_CGEW,
    MIR_CGTD,
    MIR_CGTW,
    MIR_CLED,
    MIR_CLEW,
    MIR_CLTD,
    MIR_CLTW,
    MIR_CNED,
    MIR_CNEW,
    MIR_COPY,
    MIR_D,
    MIR_EXCCODE,
    MIR_EXCCUR,
    MIR_EXCISA,
    MIR_EXTWD,
    MIR_FLOWLD,
    MIR_GETATTR,
    MIR_INITCALL,
    MIR_MAP_GET,
    MIR_MAP_HAS,
    MIR_MAP_LEN,
    MIR_MAP_PUT,
    MIR_MULD,
    MIR_MULW,
    MIR_NEGD,
    MIR_NEGW,
    MIR_NEWOBJ,
    MIR_NEWSEQ,
    MIR_NOTB,
    MIR_ORW,
    MIR_P,
    MIR_RETLOD,
    MIR_S,
    MIR_SEQGET,
    MIR_SEQLEN,
    MIR_SEQPUSH,
    MIR_SEQSET,
    MIR_SETATTR,
    MIR_SUBD,
    MIR_SUBW,
    MIR_TRYCALL,
    MIR_TRYICMP,
    MIR_TRYNE,
    MIR_TRYPACK,
    MIR_VOID,
    MIR_W,
    MIR_XORW,
    MirBuilder,
    MirFunction,
    MirModule,
)
from pyscriptc.stdmore import COMPARE_CLASSES
from pyscriptc.tacc import tacc, tget, thas, tisnode, titems, tset
from pyscriptc.tirserde import dict_to_node

I64_MIN = -9223372036854775807 - 1
I64_MAX = 9223372036854775807

# The one exception the leaf slice raises: `range`'s zero-step check. The
# code mirrors `builtins.EXCEPTIONS["ValueError"]`, spelled as an int
# literal per the self-host spell (`pyscriptc.builtins` is not in the
# closed import table); a drift is a byte-identity failure, not a silent
# wrong code.
EXC_VALUE_ERROR = 51

# The exception-name to code table the try handler match reads, spelled
# as int literals per the self-host spell (`pyscriptc.builtins` is not in
# the closed import table). It mirrors `EXCEPTIONS` then
# `RESERVED_EXCEPTIONS`: `_exc_match` consults the first table, then the
# second, and skips a name neither carries. A drift is a byte-identity
# failure, not a silent wrong match.
_MIR_EXC = {
    "BaseException": 1,
    "BaseExceptionGroup": 2,
    "ExceptionGroup": 3,
    "GeneratorExit": 4,
    "KeyboardInterrupt": 5,
    "SystemExit": 6,
    "Exception": 7,
    "ArithmeticError": 8,
    "FloatingPointError": 9,
    "OverflowError": 10,
    "ZeroDivisionError": 11,
    "AssertionError": 12,
    "AttributeError": 13,
    "BufferError": 14,
    "EOFError": 15,
    "ImportError": 16,
    "ModuleNotFoundError": 17,
    "LookupError": 18,
    "IndexError": 19,
    "KeyError": 20,
    "MemoryError": 21,
    "NameError": 22,
    "UnboundLocalError": 23,
    "OSError": 24,
    "BlockingIOError": 25,
    "ChildProcessError": 26,
    "ConnectionError": 27,
    "BrokenPipeError": 28,
    "ConnectionAbortedError": 29,
    "ConnectionRefusedError": 30,
    "ConnectionResetError": 31,
    "FileExistsError": 32,
    "FileNotFoundError": 33,
    "InterruptedError": 34,
    "IsADirectoryError": 35,
    "NotADirectoryError": 36,
    "PermissionError": 37,
    "ProcessLookupError": 38,
    "TimeoutError": 39,
    "ReferenceError": 40,
    "RuntimeError": 41,
    "NotImplementedError": 42,
    "RecursionError": 43,
    "StopAsyncIteration": 44,
    "StopIteration": 45,
    "SyntaxError": 46,
    "IndentationError": 47,
    "TabError": 48,
    "SystemError": 49,
    "TypeError": 50,
    "ValueError": 51,
    "UnicodeError": 52,
    "UnicodeDecodeError": 53,
    "UnicodeEncodeError": 54,
    "UnicodeTranslateError": 55,
    "Warning": 56,
    "BytesWarning": 57,
    "DeprecationWarning": 58,
    "EncodingWarning": 59,
    "FutureWarning": 60,
    "ImportWarning": 61,
    "PendingDeprecationWarning": 62,
    "ResourceWarning": 63,
    "RuntimeWarning": 64,
    "SyntaxWarning": 65,
    "UnicodeWarning": 66,
    "UserWarning": 67,
    "EnvironmentError": 24,
    "IOError": 24,
    # `RESERVED_EXCEPTIONS` names `EXCEPTIONS` does not carry; the three it
    # shares (`GeneratorExit`, `StopAsyncIteration`, `TimeoutError`) keep
    # the `EXCEPTIONS` codes `_exc_match` reads first.
    "CancelledError": 2147483634,
    "Empty": 2147483636,
    "Full": 2147483637,
}
# `builtins.USER_EXC_BASE`: a handler `codes` entry at or above it is a
# user class and lowers to an `icmp eq` the slice does not carry.
_MIR_USER_EXC_BASE = 256


class MirLowerError(Exception):
    """A payload the leaf slice refuses. The class is local (the errors
    module is not importable under the closed import table) and the name is
    distinct from `errors.IRError`, which the census lowerer counts as a
    duplicate class definition; callers catch the base exception, so the
    shape is what matters."""

    pass


def _fits_i64(value: int) -> bool:
    return I64_MIN <= value <= I64_MAX


# The binary op to the MIR op, per operand kind. `//` and `%` on ints and
# `/`/`%`/`//`/`**` on floats go through runtime helpers; they are part of
# the slice through `HELPER_OPS` below.
_W_BINOPS = {
    "+": MIR_ADDW,
    "-": MIR_SUBW,
    "*": MIR_MULW,
    "&": MIR_ANDW,
    "|": MIR_ORW,
    "^": MIR_XORW,
}
_D_BINOPS = {
    "+": MIR_ADDD,
    "-": MIR_SUBD,
    "*": MIR_MULD,
}
_W_CMPOPS = {
    "<": MIR_CLTW,
    "<=": MIR_CLEW,
    ">": MIR_CGTW,
    ">=": MIR_CGEW,
    "==": MIR_CEQW,
    "!=": MIR_CNEW,
}
_D_CMPOPS = {
    "<": MIR_CLTD,
    "<=": MIR_CLED,
    ">": MIR_CGTD,
    ">=": MIR_CGED,
    "==": MIR_CEQD,
    "!=": MIR_CNED,
}

# The str compare predicate suffixes: `ps_str_cmp` returns an i32
# ordering and the direct path's `icmp` reads it against 0.
_STR_CMPS = {
    "==": "eq",
    "!=": "ne",
    "<": "slt",
    "<=": "sle",
    ">": "sgt",
    ">=": "sge",
}

_FLIP = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "==": "==", "!=": "!="}
_IFCMP_NAMES = {"<": "lt", "<=": "le", ">": "gt", ">=": "ge", "==": "eq", "!=": "ne"}


def _int_float_operands(
    lexpr: Dict[str, Any], rexpr: Dict[str, Any]
) -> tuple[Dict[str, Any], Dict[str, Any], bool] | None:
    """The int operand, the float operand and whether the int is on the
    left, when a compare is an int against a float. The frontend spells the
    int side as an `int_to_float` cast of the int, so that cast marks the
    pair - the direct emitter's `_int_float_operands` mirrored on the HIR
    dicts."""
    if (
        tacc(lexpr, "kind") == "cast"
        and tacc(lexpr, "op") == "int_to_float"
        and tacc(tacc(rexpr, "type"), "kind") == "float"
    ):
        return tacc(lexpr, "value"), rexpr, True
    if (
        tacc(rexpr, "kind") == "cast"
        and tacc(rexpr, "op") == "int_to_float"
        and tacc(tacc(lexpr, "type"), "kind") == "float"
    ):
        return tacc(rexpr, "value"), lexpr, False
    return None


# The ps-helper-backed binary ops the slice lowers, per operand kind.
_W_HELPER_OPS = {
    "//": "floordiv",
    "%": "imod",
    "//nz": "floordivnz",
    "%nz": "imodnz",
    "<<": "ishl",
    ">>": "ishr",
}
_D_HELPER_OPS = {
    "/": "fdiv",
    "%": "fmod",
    "//": "ffloordiv",
    "**": "fpow",
}

_EXPR_KINDS = frozenset(
    {
        "const",
        "name",
        "binary",
        "compare",
        "unary",
        "call",
        "cast",
        "list",
        "dict",
        "subscript",
        "attr",
        "contains",
    }
)
_STMT_KINDS = frozenset({"assign", "expr", "return", "pass", "if", "while", "raise", "setitem", "setattr", "try"})


def supported_type(typ: Dict[str, Any]) -> bool:
    """The slice test for one HIR type record.

    Scalars ride their existing tags (`str` rides `MIR_S`); `list[int]`
    and `list[float]` ride the shared `MIR_P` pointer tag. The element
    type stays in HIR: MIR sees only the pointer shape, so nested or
    non-scalar element lists stay out.

    A `class` value rides `MIR_P` too: every class kind qualifies at the
    type level, and the constructor call, the field ops and the
    call/return walks gate which class shapes the slice carries — the
    `tuple_N_*` unpacking classes and user classes whose constructor
    arguments and fields stay in the slice.
    """
    kind: str = tacc(typ, "kind")
    if kind in ("int", "float", "bool", "str"):
        return True
    if kind == "union":
        # The closed tagged union is one rc-first pointer at the ABI. MIR
        # carries the pointer shape only; the arm semantics stay in the
        # lowering's tag tests and projections.
        return True
    if kind == "class":
        return thas(typ, "name")
    if kind == "dict":
        key: Dict[str, Any] = tacc(typ, "key")
        value: Dict[str, Any] = tacc(typ, "value")
        kkind: str = tacc(key, "kind")
        tuple_key = kkind == "class" and tacc(key, "name").startswith("tuple_")
        return (kkind in ("int", "str") or tuple_key) and supported_type(value)
    if kind == "iter":
        # The iterator shell rides MIR_P exactly like the sequence it
        # wraps: the cursor state is the runtime record's business, mir
        # sees only the pointer shape.
        return _supported_seq_elem(tacc(typ, "elem"))
    if kind == "bytearray":
        # The mutable byte sequence (issue #2477) is the same pointer
        # shape as every sequence - one rc-first header the mir lane
        # never looks inside; the byte packing is the runtime's business.
        return True
    if kind != "list":
        return False
    return _supported_seq_elem(tacc(typ, "elem"))


def _supported_seq_elem(elem: Dict[str, Any]) -> bool:
    """The element types a sequence value may carry: int, float and str
    at the leaves, and the rc-first shell kinds recursively (the ABI is
    one pointer tag either way; the element semantics stay in HIR). tuple
    elements stay out: their records carry no rc word."""
    ekind: str = tacc(elem, "kind")
    if ekind in ("int", "float", "str", "bool"):
        return True
    if ekind == "union":
        return True
    if ekind in ("list", "dict", "set"):
        # The shell element kinds ride the same rc-first object-member
        # discipline the emitter keys on `_shell_elem_container`.
        return supported_type(elem)
    if ekind == "class":
        # Slice (d) of the step-3 layout program: tuple classes are
        # rc-first records since slice (a), and the items rows are born
        # counted - the historical exclusion's rationale ("their records
        # carry no rc word") is exactly what the layout program retired.
        # User classes as elements stay out: their member discipline is
        # the slice (c) surface, a separate admission.
        name: str = tacc(elem, "name")
        return name.startswith("tuple_")
    return False


def _tuple_key_name(typ: Dict[str, Any]) -> str:
    """The synthetic class name when one type is a tuple-key shape."""
    if tacc(typ, "kind") != "class":
        return ""
    name: str = tacc(typ, "name")
    if name.startswith("tuple_"):
        return name
    return ""


def _map_key_kind(typ: Dict[str, Any]) -> int:
    """The runtime map key kind of a supported key type."""
    kind: str = tacc(typ, "kind")
    if kind == "int":
        return 1
    if kind == "str":
        return 2
    if _tuple_key_name(typ) != "":
        return 4
    return 0


def _mark_tuple_key(fn: MirFunction, index: int, key_type: Dict[str, Any]) -> None:
    """Carry the tuple-key class shape across the type-erased MIR op."""
    name: str = _tuple_key_name(key_type)
    if name != "":
        fn.helpers[index] = "key " + name


def _is_supported_list(typ: Dict[str, Any]) -> bool:
    tkind: str = tacc(typ, "kind")
    return tkind == "list" and supported_type(typ)


def _is_supported_class(typ: Dict[str, Any]) -> bool:
    tkind: str = tacc(typ, "kind")
    return tkind == "class" and supported_type(typ)


def _supported_field_type(typ: Dict[str, Any]) -> bool:
    """The field types an `attr`/`setattr` pair may carry.

    Scalars and nested tuple classes load and store as plain LLVM
    values; `str`/`bytes` fields ride the narrow/widen pair both lanes
    emit, `none` fields are placeholder bytes, and the pointer
    containers stay out until their own slice lands.
    """
    fkind: str = tacc(typ, "kind")
    if fkind in ("int", "float", "bool"):
        return True
    if fkind in ("str", "bytes"):
        # The narrow/widen pair exists in both lanes now (slice (c) of the
        # step-3 layout program): the read widens with a retain, the store
        # narrows with retain-new/release-old, and the teardown walker's
        # kind-1 entry ends the field's own reference at the instance's
        # death.
        return True
    if fkind == "class":
        return supported_type(typ)
    if fkind == "union":
        # Optional unions store the payload cell as one rc-first pointer in
        # the synthetic class layout; the same retain/release object-field
        # discipline the container kinds use applies.
        return supported_type(typ)
    if fkind in ("list", "dict"):
        # The object-field read/write pair exists in the mir emission
        # (slice (c) second half): the read retains - it owns a
        # reference, the same rule the str backing reads follow - and
        # the store retains the new and releases the old. The lane's
        # consume machinery carries the reader's reference exactly like
        # a construction's, so the admission is the element discipline
        # of the container type itself.
        return supported_type(typ)
    return False


def supported_expr(expr: Dict[str, Any]) -> bool:
    """The slice test for one expression node, recursive over its children."""
    kind: str = tacc(expr, "kind")
    if kind not in _EXPR_KINDS:
        return False
    if kind == "call":
        return _supported_call(expr)
    if kind == "const":
        typ: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(typ, "kind")
        if tkind not in ("int", "float", "bool", "str"):
            return False
        if tkind == "int":
            raw: str = tacc(expr, "value")
            if not _fits_i64(int(raw)):
                return False
        return True
    if kind == "name":
        return supported_type(tacc(expr, "type"))
    if kind == "list":
        if not _is_supported_list(tacc(expr, "type")):
            return False
        elems: list[Dict[str, Any]] = tacc(expr, "elems")
        for elem in elems:
            if not supported_expr(elem):
                return False
        return True
    if kind == "dict":
        if not supported_type(tacc(expr, "type")):
            return False
        pairs: list[Dict[str, Any]] = tacc(expr, "pairs")
        for pair in pairs:
            if not supported_expr(tacc(pair, "key")) or not supported_expr(tacc(pair, "value")):
                return False
        return True
    if kind == "subscript":
        value: Dict[str, Any] = tacc(expr, "value")
        index: Dict[str, Any] = tacc(expr, "index")
        vkind: str = _type_kind(tacc(value, "type"))
        if vkind == "str":
            # `s[i]`: the direct path's `ps_str_get` buffer-out call; the
            # index must be an int and the result a one-character str.
            itype: Dict[str, Any] = tacc(index, "type")
            ikind: str = tacc(itype, "kind")
            if ikind != "int":
                return False
            rtype: Dict[str, Any] = tacc(expr, "type")
            rkind: str = tacc(rtype, "kind")
            if rkind != "str":
                return False
            return supported_expr(value) and supported_expr(index)
        if vkind == "dict":
            # A dict load: the key kind must match the dict's key type
            # and the loaded value must stay inside the slice's types.
            vtype: Dict[str, Any] = tacc(value, "type")
            if not supported_type(vtype):
                return False
            if _type_kind(tacc(index, "type")) != _type_kind(tacc(vtype, "key")):
                return False
            if not supported_type(tacc(expr, "type")):
                return False
            return supported_expr(value) and supported_expr(index)
        if vkind == "bytearray":
            # `ba[i]` (issue #2477): the byte widens to the int lane, the
            # runtime op carries the normalization and bounds discipline.
            itype = tacc(index, "type")
            if tacc(itype, "kind") != "int":
                return False
            if _type_kind(tacc(expr, "type")) != "int":
                return False
            return supported_expr(value) and supported_expr(index)
        if not _is_supported_list(tacc(value, "type")):
            return False
        itype = tacc(index, "type")
        ikind = tacc(itype, "kind")
        if ikind != "int":
            return False
        return supported_expr(value) and supported_expr(index)
    if kind == "attr":
        # A field read off a tuple-class value: the object must be an
        # in-slice class and the field's type one the attr ops carry.
        value = tacc(expr, "value")
        vtyp: Dict[str, Any] = tacc(value, "type")
        if not _is_supported_class(vtyp):
            return False
        if not _supported_field_type(tacc(expr, "type")):
            return False
        return supported_expr(value)
    if kind == "unary":
        typ = tacc(expr, "type")
        tkind = tacc(typ, "kind")
        if tkind not in ("int", "float", "bool"):
            return False
        op: str = tacc(expr, "op")
        if op == "not":
            return tkind == "bool" and supported_expr(tacc(expr, "operand"))
        if op == "~":
            return tkind == "int" and supported_expr(tacc(expr, "operand"))
        if op != "-":
            return False
        return tkind in ("int", "float") and supported_expr(tacc(expr, "operand"))
    if kind == "binary":
        return _supported_binary(expr)
    if kind == "compare":
        return _supported_compare(expr)
    if kind == "contains":
        return _supported_contains(expr)
    if kind == "cast":
        return _supported_cast(expr)
    return False


def _supported_cast(expr: Dict[str, Any]) -> bool:
    """The slice test for one cast expression.

    The IR admits one cast today, `int_to_float` (`ir.py` validates the
    op), which the emitter renders as `sitofp i64 ... to double`: the
    operand must be an in-slice int and the result a float. Anything
    else stays outside.
    """
    op: str = tacc(expr, "op")
    if op != "int_to_float":
        return False
    typ: Dict[str, Any] = tacc(expr, "type")
    tkind: str = tacc(typ, "kind")
    if tkind != "float":
        return False
    value: Dict[str, Any] = tacc(expr, "value")
    vtyp: Dict[str, Any] = tacc(value, "type")
    vkind: str = tacc(vtyp, "kind")
    if vkind != "int":
        return False
    return supported_expr(value)


def _supported_print(expr: Dict[str, Any]) -> bool:
    """The slice test for one `print` call.

    The rest is a value the walk has to cover; `print` is the void
    statement-call form the slice lowers itself, so the callee check is
    the builtin's name, the kwargs are out (the sep/end walk is not in
    the slice), and every argument is a scalar or str in the slice.
    """
    etype: Dict[str, Any] = tacc(expr, "type")
    ekind: str = tacc(etype, "kind")
    if ekind != "none":
        return False
    if thas(expr, "sep") or thas(expr, "end"):
        return False
    if thas(expr, "file"):
        stream: str = tacc(expr, "file")
        if stream != "stdout":
            # `file=sys.stderr` rides the expr as the stream tag; the
            # slice emits stdout only, so anything but the default
            # stream stays out.
            return False
    args: list[Dict[str, Any]] = tacc(expr, "args")
    for arg in args:
        atyp: Dict[str, Any] = tacc(arg, "type")
        akind: str = tacc(atyp, "kind")
        if akind not in ("int", "float", "bool", "str"):
            return False
        if not supported_expr(arg):
            return False
    return True


def _supported_call(expr: Dict[str, Any]) -> bool:
    """The slice test for one call expression.

    A `print` call is the void builtin form (see `_supported_print`);
    `len`, `str` and `int` are the admitted builtin forms, and the
    `builtins` module's `int`/`bin`/`hex`/`oct` are the admitted abi
    forms (see `_supported_builtin_call`/`_supported_module_call`).
    Everything else names a plain same-module user function: the callee
    record's kind is `function` (the IR's spelling for a same-module name
    resolved at lowering), the name is defined by a function of this
    module (checked against `supported_fn`'s own param/return rules by
    the caller through `_callee_in_slice`), and every argument is in the
    slice. Class constructor calls admit the same way (the
    `MIR_INITCALL` form). Everything else (other builtins, other module
    members, methods, value callees) stays outside.
    """
    callee: Dict[str, Any] = tacc(expr, "callee")
    ckind: str = tacc(callee, "kind")
    if ckind == "value":
        # A call through a variable target carries `target`, not `name`,
        # and is outside the slice either way.
        return False
    cname: str = tacc(callee, "name")
    # The str builtins admit first; a `len` of a list falls through to
    # the list arm below, and the `builtins` module's bin/hex/oct admit
    # before `list.append`'s own arm (`builtins.int` rides the rt-call
    # shape in the module arm).
    if ckind == "builtin" and _supported_builtin_call(cname, expr):
        return True
    if ckind == "module":
        bmodule: str = tacc(callee, "module")
        if bmodule == "builtins" and _supported_module_call(expr):
            return True
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if ckind == "function":
        for arg in args:
            atyp: Dict[str, Any] = tacc(arg, "type")
            akind: str = tacc(atyp, "kind")
            if (
                akind not in ("int", "float", "bool", "str", "union")
                and not _is_supported_list(atyp)
                and not _is_supported_class(atyp)
                and akind != "dict"
            ):
                return False
            if not supported_expr(arg):
                return False
        return True
    if ckind == "class":
        # A `tuple_N_*` constructor keeps the bare-alloc form: the IR
        # emits it with no arguments (fields are written by `setattr`
        # after the call). Every other class call is the user-class
        # constructor (`MIR_INITCALL`): each argument must be in the
        # slice and the result a class value.
        cname: str = tacc(callee, "name")
        rtype: Dict[str, Any] = tacc(expr, "type")
        if not _is_supported_class(rtype):
            return False
        if cname.startswith("tuple_"):
            return len(args) == 0
        for arg in args:
            if not supported_expr(arg):
                return False
        return True
    if ckind == "method":
        return _supported_method_call(callee, expr)
    if ckind == "builtin":
        cname: str = tacc(callee, "name")
        if cname == "print":
            return _supported_print(expr)
        if cname == "len" and len(args) == 1:
            arg: Dict[str, Any] = args[0]
            atype: Dict[str, Any] = tacc(arg, "type")
            ak: str = _type_kind(atype)
            if _is_supported_list(atype) or (ak == "dict" and supported_type(atype)) or ak == "bytearray":
                return supported_expr(arg)
            return False
        return False
    if ckind == "module":
        cmodule: str = tacc(callee, "module")
        mname: str = tacc(callee, "name")
        if cmodule == "builtins" and mname == "list.append":
            symbol: str = tacc(expr, "symbol")
            if symbol == "ps_list_push" and len(args) == 2:
                seq_arg: Dict[str, Any] = args[0]
                elem_arg: Dict[str, Any] = args[1]
                return (
                    _is_supported_list(tacc(seq_arg, "type"))
                    and supported_type(tacc(elem_arg, "type"))
                    and supported_expr(seq_arg)
                    and supported_expr(elem_arg)
                )
        if cmodule == "builtins" and mname == "dict" and len(args) == 1 and _expr_symbol(expr) == "ps_copy_map":
            # dict(d) copies the map: keys and values arrive retained per
            # the kind tags inside the runtime composite (shell values
            # included since the obj-put fix), so the result is an owning
            # construction of exactly the input's type.
            copy_arg: Dict[str, Any] = args[0]
            copy_atype: Dict[str, Any] = tacc(copy_arg, "type")
            if _type_kind(copy_atype) == "dict" and supported_type(copy_atype) and supported_expr(copy_arg):
                return True
        if cmodule == "builtins" and mname == "dict.items" and len(args) == 1:
            # Slice (d) of the step-3 layout program: the rows are born
            # counted (the runtime writes the tuple class's rc word and
            # retains the members the row references), and the seq owns
            # them through its object cell kind - the teardown ends the
            # rows exactly like class instances. Scalar/str member dicts
            # only for now: the object-member retain path in the packing
            # is written, but the tuple-class registration the member
            # walk needs lands with the class admission audit.
            items_arg: Dict[str, Any] = args[0]
            items_atype: Dict[str, Any] = tacc(items_arg, "type")
            if (
                _type_kind(items_atype) == "dict"
                and supported_type(items_atype)
                and _is_supported_list(tacc(expr, "type"))
                and thas(expr, "symbol")
                and _expr_symbol(expr) == "ps_dict_items"
                and supported_expr(items_arg)
            ):
                return True
        if cmodule == "builtins" and mname in ("dict.keys", "dict.values") and len(args) == 1:
            arg: Dict[str, Any] = args[0]
            atype: Dict[str, Any] = tacc(arg, "type")
            if mname == "dict.values":
                # ps_dict_values copies the cells and retains only the
                # str/bytes ones: a shell member would arrive unretained,
                # and the counting discipline would release a reference
                # the copy never took. Scalar and str values only.
                elem_kind: str = _type_kind(tacc(tacc(expr, "type"), "elem"))
                if elem_kind not in ("int", "float", "bool", "str", "bytes"):
                    return False
            if (
                _type_kind(atype) == "dict"
                and supported_type(atype)
                and _is_supported_list(tacc(expr, "type"))
                and thas(expr, "symbol")
                and _expr_symbol(expr) in ("ps_dict_keys", "ps_dict_values")
                and supported_expr(arg)
            ):
                return True
        if cmodule == "builtins" and mname == "format":
            return _supported_format(expr)
        if cmodule == "builtins" and mname in _CONTAINER_REPR_CALLS:
            return _supported_container_repr(expr)
        if _rt_call_shape(cmodule, mname, expr):
            if cmodule == "builtins" and mname == "str_repeat":
                # A top-level str const materializes lazily at this call
                # rather than at its argument position. That is only a
                # byte-order difference here: the materialization is
                # effect-free, and the lane's correctness contract is
                # CPython behavior rather than direct-lane byte identity.
                return True
            return _rt_args_order_ok(args)
    return False


# The `builtins` callee names a lowered `print(container)` argument
# carries: `seq_repr` for a list or set, `map_repr` for a dict. Each is an
# abi call whose `ps_*_repr` symbol the IR record spells.
_CONTAINER_REPR_CALLS = frozenset({"seq_repr", "map_repr"})


def _supported_container_repr(expr: Dict[str, Any]) -> bool:
    """The slice test for a `print` container repr call.

    The admitted shape is the lowering's own: the container value first
    (a supported list or dict), then the str const repr spec the
    runtime parses (`pyscriptc.reprspec.type_spec`; a PsSeq cell is only
    a byte size, so the element type rides the call as text), the int
    const `is_set` tag on the seq form, and a str result.
    """
    if not thas(expr, "symbol"):
        return False
    symbol: str = _expr_symbol(expr)
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if _type_kind(tacc(expr, "type")) != "str":
        return False
    if symbol == "ps_seq_repr":
        if len(args) != 3:
            return False
        first: Dict[str, Any] = args[0]
        if _type_kind(tacc(first, "type")) != "list":
            return False
        spec_arg, tag_args = args[1], args[2:]
    elif symbol == "ps_map_repr":
        if len(args) != 2:
            return False
        first = args[0]
        if _type_kind(tacc(first, "type")) != "dict":
            return False
        spec_arg, tag_args = args[1], args[1:1]
    else:
        return False
    if tacc(spec_arg, "kind") != "const" or _type_kind(tacc(spec_arg, "type")) != "str":
        return False
    for tag_arg in tag_args:
        if tacc(tag_arg, "kind") != "const" or _type_kind(tacc(tag_arg, "type")) != "int":
            return False
    return supported_expr(first)


def _supported_format(expr: Dict[str, Any]) -> bool:
    """The slice test for `builtins.format` (`ps_str_format`).

    The admitted shape is the positional percent/dot form: a str format
    constant first, then int/float arguments only (the `%ps.arg` marshal
    covers those two kinds), no keyword names and a str result. The
    style rides the call marker since MIR carries no expr payload.
    """
    if not thas(expr, "symbol") or _expr_symbol(expr) != "ps_str_format":
        return False
    if thas(expr, "format_kwnames"):
        nkw: int = tacc(expr, "format_kwnames")
        if nkw != 0:
            return False
    style: str = "percent"
    if thas(expr, "format_style"):
        style = _opt_str(expr, "format_style")
    if style != "percent" and style != "dot":
        return False
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if len(args) < 2:
        return False
    fmt_arg: Dict[str, Any] = args[0]
    if _type_kind(tacc(fmt_arg, "type")) != "str":
        return False
    if not supported_expr(fmt_arg):
        return False
    for arg in args[1:]:
        akind: str = _type_kind(tacc(arg, "type"))
        if akind != "int" and akind != "float":
            return False
        if not supported_expr(arg):
            return False
    return _type_kind(tacc(expr, "type")) == "str"


def _supported_method_call(callee: Dict[str, Any], expr: Dict[str, Any]) -> bool:
    """The slice test for one method call.

    `str.join` admits the separator (a str, carried as `args[0]`), one
    `list[str]` argument and a str result. `str.split`/`str.rsplit`
    admit the receiver (a str, `args[0]`), an optional str separator
    and an optional int maxsplit, with a `list[str]` result. Every
    other method stays outside.
    """
    if not thas(callee, "receiver"):
        return False
    receiver_kind: str = tacc(callee, "receiver")
    name: str = tacc(callee, "name")
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if receiver_kind in ("int", "float"):
        # The scalar numeric queries: no ownership anywhere, the answer
        # is a plain int or bool. Admitting them keeps the containers
        # around them inside the lane.
        if receiver_kind == "int" and name in ("bit_count", "bit_length"):
            if len(args) != 1 or _type_kind(tacc(expr, "type")) != "int":
                return False
            return supported_expr(args[0])
        if name == "is_integer":
            if len(args) != 1 or _type_kind(tacc(expr, "type")) != "bool":
                return False
            return supported_expr(args[0])
        return False
    if receiver_kind != "str":
        return False
    if name == "split" or name == "rsplit":
        return _supported_str_split(expr)
    if name == "splitlines":
        # The line split: the receiver borrows inside the runtime, the
        # optional keepends flag is a plain bool, the result counts the
        # way split's `list[str]` counts.
        if len(args) not in (1, 2):
            return False
        sltype: Dict[str, Any] = tacc(expr, "type")
        if _type_kind(sltype) != "list" or _type_kind(tacc(sltype, "elem")) != "str":
            return False
        if _type_kind(tacc(args[0], "type")) != "str" or not supported_expr(args[0]):
            return False
        if len(args) == 2:
            keepends_arg: Dict[str, Any] = args[1]
            if _type_kind(tacc(keepends_arg, "type")) != "bool" or not supported_expr(keepends_arg):
                return False
        return True
    if name == "startswith" or name == "endswith":
        # The scalar predicates borrow receiver and argument inside the
        # runtime and answer a bool; the consumption release of the
        # operands is the emission's, the same contract the compare
        # helper documents.
        if len(args) not in (2, 4) or _type_kind(tacc(expr, "type")) != "bool":
            return False
        pred_arg: Dict[str, Any] = args[1]
        if _type_kind(tacc(pred_arg, "type")) != "str":
            return False
        # The HIR side only produces the four-value form after proving both
        # bounds int; the lane question here is only whether their expressions
        # are in the MIR subset.
        for bound in args[2:]:
            if not supported_expr(bound):
                return False
        return supported_expr(args[0]) and supported_expr(pred_arg)
    if name in (
        "isdigit",
        "isdecimal",
        "isnumeric",
        "isprintable",
        "istitle",
        "isidentifier",
        "isascii",
        "isalpha",
        "isalnum",
        "isspace",
        "isupper",
        "islower",
    ):
        # The lone-receiver boolean scans: nothing borrows but the
        # receiver, the answer carries no ownership.
        if len(args) != 1 or _type_kind(tacc(expr, "type")) != "bool":
            return False
        return supported_expr(args[0])
    if name == "count" or name == "index" or name == "rindex":
        # The scalar scans answer an i64 borrowing receiver and needle
        # inside the runtime, the same shape as the searches.
        if len(args) != 2 or _type_kind(tacc(expr, "type")) != "int":
            return False
        scan_arg: Dict[str, Any] = args[1]
        if _type_kind(tacc(scan_arg, "type")) != "str":
            return False
        return supported_expr(args[0]) and supported_expr(scan_arg)
    if name == "find" or name == "rfind":
        # The scalar search: receiver and needle borrow inside the
        # runtime, the i64 answer carries no ownership.
        if len(args) != 2 or _type_kind(tacc(expr, "type")) != "int":
            return False
        needle: Dict[str, Any] = args[1]
        if _type_kind(tacc(needle, "type")) != "str":
            return False
        return supported_expr(args[0]) and supported_expr(needle)
    if name == "replace":
        # The three-str buf-out substitution (the optional count is a
        # plain int): a str construction whose counting mirrors the
        # case-mappings.
        if len(args) not in (3, 4) or _type_kind(tacc(expr, "type")) != "str":
            return False
        for rep_arg in args[:3]:
            if _type_kind(tacc(rep_arg, "type")) != "str":
                return False
        if len(args) == 4 and _type_kind(tacc(args[3], "type")) != "int":
            return False
        return all(supported_expr(rep_arg) for rep_arg in args)
    if name in ("ljust", "rjust", "center"):
        # The justify paddings: a str construction borrowing receiver
        # and the optional fill; the width argument is a plain int.
        if len(args) not in (2, 3) or _type_kind(tacc(expr, "type")) != "str":
            return False
        if _type_kind(tacc(args[0], "type")) != "str":
            return False
        if _type_kind(tacc(args[1], "type")) != "int":
            return False
        if len(args) == 3 and _type_kind(tacc(args[2], "type")) != "str":
            return False
        return all(supported_expr(justify_arg) for justify_arg in args)
    if name in ("zfill", "expandtabs"):
        # The width paddings: a str construction borrowing only the
        # receiver; the width argument is a plain int.
        if len(args) != 2 or _type_kind(tacc(expr, "type")) != "str":
            return False
        if _type_kind(tacc(args[0], "type")) != "str":
            return False
        if _type_kind(tacc(args[1], "type")) != "int":
            return False
        return supported_expr(args[0]) and supported_expr(args[1])
    if name in ("strip", "lstrip", "rstrip") and len(args) == 2:
        # The strip-chars forms: the same buf-out construction borrowing
        # receiver and chars set inside the runtime.
        if _type_kind(tacc(expr, "type")) != "str":
            return False
        for strip_arg in args:
            if _type_kind(tacc(strip_arg, "type")) != "str":
                return False
        return all(supported_expr(strip_arg) for strip_arg in args)
    if name in ("removeprefix", "removesuffix"):
        # The two-str affix removals: a str construction whose counting
        # mirrors the case-mappings, borrowing receiver and affix inside
        # the runtime.
        if len(args) != 2 or _type_kind(tacc(expr, "type")) != "str":
            return False
        for affix_arg in args:
            if _type_kind(tacc(affix_arg, "type")) != "str":
                return False
        return all(supported_expr(affix_arg) for affix_arg in args)
    if name in ("upper", "lower", "strip", "lstrip", "rstrip", "title", "capitalize", "swapcase", "casefold"):
        # The no-argument case-mappings and the whitespace strips: the
        # receiver is the lone argument, the result is a str construction
        # the slot and consumer machinery counts the way join's result
        # counts.
        if len(args) != 1 or _type_kind(tacc(expr, "type")) != "str":
            return False
        return supported_expr(args[0])
    if name != "join":
        return False
    if len(args) != 2:
        return False
    sep: Dict[str, Any] = args[0]
    seq: Dict[str, Any] = args[1]
    if _type_kind(tacc(sep, "type")) != "str":
        return False
    seq_type: Dict[str, Any] = tacc(seq, "type")
    if _type_kind(seq_type) != "list" or _type_kind(tacc(seq_type, "elem")) != "str":
        return False
    if _type_kind(tacc(expr, "type")) != "str":
        return False
    return supported_expr(sep) and supported_expr(seq)


def _supported_str_split(expr: Dict[str, Any]) -> bool:
    """The slice test for `str.split`/`str.rsplit`.

    The receiver is `args[0]` (a str); `args[1]` is the optional str
    separator and `args[2]` the optional int maxsplit, the arities the
    direct `ps_str_split_m` arm renders. The result is `list[str]`.
    """
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if len(args) < 1 or len(args) > 3:
        return False
    recv: Dict[str, Any] = args[0]
    if _type_kind(tacc(recv, "type")) != "str" or not supported_expr(recv):
        return False
    rtype: Dict[str, Any] = tacc(expr, "type")
    if _type_kind(rtype) != "list" or _type_kind(tacc(rtype, "elem")) != "str":
        return False
    if len(args) >= 2:
        sep: Dict[str, Any] = args[1]
        if _type_kind(tacc(sep, "type")) != "str" or not supported_expr(sep):
            return False
    if len(args) == 3:
        maxsplit: Dict[str, Any] = args[2]
        if _type_kind(tacc(maxsplit, "type")) != "int" or not supported_expr(maxsplit):
            return False
    return True


def _opt_str(expr: Dict[str, Any], key: str) -> str:
    """An optional str payload on an expr record; `""` when absent."""
    if not thas(expr, key):
        return ""
    val: str = tacc(expr, key)
    return val


def _expr_symbol(expr: Dict[str, Any]) -> str:
    """The `symbol` payload of a call expr; `""` when the key is absent."""
    if not thas(expr, "symbol"):
        return ""
    symbol: str = tacc(expr, "symbol")
    return symbol


def _type_kind(typ: Dict[str, Any]) -> str:
    """The `kind` string of an IR type record; the record binds to a
    concrete container first so the element read stays typed."""
    kind: str = tacc(typ, "kind")
    return kind


def _rt_call_shape(cmodule: str, mname: str, expr: Dict[str, Any]) -> bool:
    """The slice test for a runtime-ABI module call.

    These are the `module` calls the direct emitter renders through
    `_emit_abi`/`_emit_math` (a `ps_*` symbol, no same-module callee):
    `math.sqrt`, and the `builtins` `sum`/`repeat`/`int` forms whose IR
    carries a `symbol`. The argument and result types must stay inside
    the scalar/list slice; everything else stays outside.
    """
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if cmodule == "math" and mname == "sqrt":
        # `math.sqrt` is not an `_abi_call`, so the IR carries no symbol;
        # the emitter's `_emit_math` spells `ps_math_sqrt` for it.
        if thas(expr, "symbol"):
            return False
        if len(args) != 1 or _type_kind(tacc(expr, "type")) != "float":
            return False
        arg: Dict[str, Any] = args[0]
        return _type_kind(tacc(arg, "type")) == "float" and supported_expr(arg)
    if not thas(expr, "symbol"):
        return False
    symbol: str = tacc(expr, "symbol")
    if cmodule == "builtins" and mname == "str_repeat" and symbol == "ps_str_repeat":
        # `"x" * n` borrows the source while the runtime copies it into one
        # owned backing. Only the str spelling enters here: bytes has no MIR
        # scalar tag of its own yet.
        if len(args) != 2 or _type_kind(tacc(expr, "type")) != "str":
            return False
        seq_arg: Dict[str, Any] = args[0]
        count_arg: Dict[str, Any] = args[1]
        return (
            _type_kind(tacc(seq_arg, "type")) == "str"
            and _type_kind(tacc(count_arg, "type")) == "int"
            and supported_expr(seq_arg)
            and supported_expr(count_arg)
        )
    if cmodule == "builtins" and mname == "list" and symbol == "ps_str_chars":
        # `list(s)` materializes through the pre-sized runtime expansion:
        # the input is a borrowed str, the result is one owned list[str].
        if len(args) != 1 or not _is_supported_list(tacc(expr, "type")):
            return False
        chars_arg: Dict[str, Any] = args[0]
        return _type_kind(tacc(chars_arg, "type")) == "str" and supported_expr(chars_arg)
    if cmodule == "builtins" and mname == "sum":
        if symbol != "ps_sum_i64" and symbol != "ps_sum_f64":
            return False
        if len(args) != 1 or _type_kind(tacc(expr, "type")) not in ("int", "float"):
            return False
        sum_arg: Dict[str, Any] = args[0]
        return _is_supported_list(tacc(sum_arg, "type")) and supported_expr(sum_arg)
    if cmodule == "builtins" and mname == "repeat":
        if symbol != "ps_seq_repeat" or len(args) != 2:
            return False
        if not _is_supported_list(tacc(expr, "type")):
            return False
        seq_arg: Dict[str, Any] = args[0]
        count_arg: Dict[str, Any] = args[1]
        return (
            _is_supported_list(tacc(seq_arg, "type"))
            and _type_kind(tacc(count_arg, "type")) == "int"
            and supported_expr(seq_arg)
            and supported_expr(count_arg)
        )
    if cmodule == "builtins" and mname == "concat":
        # `xs + ys` (issue #2488): the same fresh-list producer shape as
        # repeat - the runtime hands the caller one owned reference, and
        # both operands are pure reads the lane marshals like repeat's.
        if symbol != "ps_seq_concat" or len(args) != 2:
            return False
        result_t: Dict[str, Any] = tacc(expr, "type")
        result_is_list: bool = _is_supported_list(result_t)
        result_is_ba: bool = _type_kind(result_t) == "bytearray"
        if not result_is_list and not result_is_ba:
            return False
        lhs_arg: Dict[str, Any] = args[0]
        rhs_arg: Dict[str, Any] = args[1]
        if result_is_ba:
            # `ba + ba` rides the same runtime composite with the same
            # ownership shape; the operands marshal as the sequence
            # pointers the lane already carries for the mutation family.
            return (
                _type_kind(tacc(lhs_arg, "type")) == "bytearray"
                and _type_kind(tacc(rhs_arg, "type")) == "bytearray"
                and supported_expr(lhs_arg)
                and supported_expr(rhs_arg)
            )
        return (
            _is_supported_list(tacc(lhs_arg, "type"))
            and _is_supported_list(tacc(rhs_arg, "type"))
            and supported_expr(lhs_arg)
            and supported_expr(rhs_arg)
        )
    if cmodule == "builtins" and mname == "class.is":
        # Exact-runtime-layout proof for a class-only union arm. The class
        # name rides the pseudo-symbol; the object argument is borrowed.
        return (
            len(args) == 1
            and symbol.startswith("ps_obj_layout_is:")
            and _type_kind(tacc(args[0], "type")) in ("class", "union")
            and supported_expr(args[0])
        )
    if cmodule == "builtins" and mname.startswith("union."):
        # The closed-union runtime surface. Constructors copy or retain
        # their payload into the fresh cell; tag tests borrow the cell;
        # projections copy the scalar or return one owned payload
        # reference. MIR needs only the pointer/scalar marshalling - the
        # arm correctness is already the lowering's proof.
        if mname == "union.new":
            if len(args) != 2 or _type_kind(tacc(expr, "type")) != "union":
                return False
            if symbol not in (
                "ps_union_new_bool",
                "ps_union_new_int",
                "ps_union_new_float",
                "ps_union_new_str",
                "ps_union_new_bytes",
                "ps_union_new_ptr",
            ):
                return False
            return supported_expr(args[0]) and supported_expr(args[1])
        if mname == "union.get":
            if len(args) != 1 or symbol not in (
                "ps_union_bool",
                "ps_union_int",
                "ps_union_float",
                "ps_union_get_buf",
                "ps_union_ptr",
            ):
                return False
            return _type_kind(tacc(tacc(expr, "args")[0], "type")) == "union" and supported_expr(args[0])
        if mname in ("union.is", "union.scalar.is", "union.class.is"):
            if symbol not in ("ps_union_is", "ps_union_scalar_is") and not symbol.startswith("ps_union_obj_layout_is:"):
                return False
            if not args or _type_kind(tacc(args[0], "type")) != "union":
                return False
            return all(supported_expr(arg) for arg in args)
        return False
    if cmodule == "builtins" and mname == "bytearray":
        # The constructor forms (issue #2477): the int count and the int
        # list are scalar/pointer arguments the slice already marshals;
        # the result is the owning construction, counted like every
        # sequence constructor. The str/bytes-pair forms stay out until
        # the pair marshalling is proven for the family.
        if symbol == "ps_ba_zero" and len(args) == 1:
            if _type_kind(tacc(expr, "type")) != "bytearray":
                return False
            count_arg: Dict[str, Any] = args[0]
            return _type_kind(tacc(count_arg, "type")) == "int" and supported_expr(count_arg)
        if symbol == "ps_ba_from_ints" and len(args) == 1:
            if _type_kind(tacc(expr, "type")) != "bytearray":
                return False
            ints_arg: Dict[str, Any] = args[0]
            return _is_supported_list(tacc(ints_arg, "type")) and supported_expr(ints_arg)
        if symbol == "ps_ba_copy_ba" and len(args) == 1:
            if _type_kind(tacc(expr, "type")) != "bytearray":
                return False
            ba_arg: Dict[str, Any] = args[0]
            return _type_kind(tacc(ba_arg, "type")) == "bytearray" and supported_expr(ba_arg)
        return False
    if cmodule == "builtins" and mname == "bytearray.clear":
        # `ba.clear()`: the mutation lands in the borrowed receiver, so no
        # ownership crosses the boundary and the call produces nothing.
        if symbol != "ps_ba_clear" or len(args) != 1:
            return False
        clear_arg: Dict[str, Any] = args[0]
        return _type_kind(tacc(clear_arg, "type")) == "bytearray" and supported_expr(clear_arg)
    if cmodule == "builtins" and mname == "bytearray.append":
        # `ba.append(x)` (issue #2477): the receiver pointer and the int
        # value are the slice's own marshalling; the mutation lands in
        # place, so the call produces nothing and borrows both arguments.
        if symbol != "ps_ba_append" or len(args) != 2:
            return False
        recv_arg: Dict[str, Any] = args[0]
        val_arg: Dict[str, Any] = args[1]
        return (
            _type_kind(tacc(recv_arg, "type")) == "bytearray"
            and _type_kind(tacc(val_arg, "type")) == "int"
            and supported_expr(recv_arg)
            and supported_expr(val_arg)
        )
    if cmodule == "builtins" and mname == "bytearray.setitem":
        # `ba[i] = x`: the same marshalling as the append, one more scalar
        # for the index. The store lands in place; every argument borrows.
        if symbol != "ps_ba_set" or len(args) != 3:
            return False
        seq_a: Dict[str, Any] = args[0]
        idx_a: Dict[str, Any] = args[1]
        val_a: Dict[str, Any] = args[2]
        return (
            _type_kind(tacc(seq_a, "type")) == "bytearray"
            and _type_kind(tacc(idx_a, "type")) == "int"
            and _type_kind(tacc(val_a, "type")) == "int"
            and supported_expr(seq_a)
            and supported_expr(idx_a)
            and supported_expr(val_a)
        )
    if cmodule == "builtins" and mname == "iter":
        # The iterator shell construction: ps_iter_new retains the source
        # sequence itself, so the argument is a borrow and the result an
        # owning construction of the iter kind. Scalar-element sequences
        # only, the same slice the for-loop cursor already counts.
        if symbol != "ps_iter_new" or len(args) != 1:
            return False
        if _type_kind(tacc(expr, "type")) != "iter":
            return False
        it_arg: Dict[str, Any] = args[0]
        it_arg_t = tacc(it_arg, "type")
        return (_is_supported_list(it_arg_t) or _type_kind(it_arg_t) == "bytearray") and supported_expr(it_arg)
    if cmodule == "builtins" and mname in ("iter.seq", "iter.idx"):
        # The accessors borrow the shell: the sequence read answers a
        # borrowed reference the subscript consumer copies or discards,
        # the cursor read a scalar.
        if len(args) != 1:
            return False
        if symbol not in ("ps_iter_seq", "ps_iter_idx"):
            return False
        acc_arg: Dict[str, Any] = args[0]
        if _type_kind(tacc(acc_arg, "type")) != "iter":
            return False
        return supported_expr(acc_arg)
    if cmodule == "builtins" and mname == "iter.int_at":
        # The int element read borrows the shell and its cursor position;
        # the runtime layout dispatch returns a scalar, so no ownership
        # crosses the boundary.
        if symbol != "ps_iter_int_at" or len(args) != 2:
            return False
        at_arg: Dict[str, Any] = args[0]
        at_idx: Dict[str, Any] = args[1]
        return (
            _type_kind(tacc(at_arg, "type")) == "iter"
            and _type_kind(tacc(at_idx, "type")) == "int"
            and supported_expr(at_arg)
            and supported_expr(at_idx)
        )
    if cmodule == "builtins" and mname == "iter.set_idx":
        if symbol != "ps_iter_set_idx" or len(args) != 2:
            return False
        set_arg: Dict[str, Any] = args[0]
        idx_arg: Dict[str, Any] = args[1]
        return (
            _type_kind(tacc(set_arg, "type")) == "iter"
            and _type_kind(tacc(idx_arg, "type")) == "int"
            and supported_expr(set_arg)
            and supported_expr(idx_arg)
        )
    if cmodule == "builtins" and mname in ("min", "max"):
        # The scan reads the container and answers a scalar; the buf
        # spellings' str result needs its own counting audit.
        if symbol not in ("ps_min_i64", "ps_max_i64", "ps_min_f64", "ps_max_f64"):
            return False
        if len(args) != 1 or _type_kind(tacc(expr, "type")) not in ("int", "float"):
            return False
        mm_arg: Dict[str, Any] = args[0]
        return _is_supported_list(tacc(mm_arg, "type")) and supported_expr(mm_arg)
    if cmodule == "builtins" and mname in ("list.index", "list.count"):
        # The scalar scans borrow the container and answer a scalar:
        # nothing constructs, nothing transfers. The buf spellings need
        # the str counting audit, so they stay outside.
        if symbol not in ("ps_seq_index_i64", "ps_seq_index_f64", "ps_seq_count_i64", "ps_seq_count_f64"):
            return False
        if len(args) != 2 or _type_kind(tacc(expr, "type")) != "int":
            return False
        scan_seq: Dict[str, Any] = args[0]
        return _is_supported_list(tacc(scan_seq, "type")) and supported_expr(scan_seq) and supported_expr(args[1])
    if cmodule == "builtins" and mname == "list.delitem":
        # The scalar deletion drops a row that carries no reference: the
        # plain ps_seq_del is memory-complete for scalar elements, the
        # same rule the dict twin follows. The str/obj spellings stay
        # outside with the str counting audit, as insert/remove do.
        if symbol != "ps_seq_del" or len(args) != 2:
            return False
        del_seq: Dict[str, Any] = args[0]
        if not _is_supported_list(tacc(del_seq, "type")):
            return False
        return supported_expr(del_seq) and supported_expr(args[1])
    if cmodule == "builtins" and mname in ("list.insert", "list.remove"):
        # Scalar in-place mutations: the container is a pure borrow, the
        # scalar operands carry no ownership, and the result is none.
        # The buf spellings stay outside with the str counting audit.
        if symbol not in ("ps_seq_insert_i64", "ps_seq_insert_f64", "ps_seq_remove_i64", "ps_seq_remove_f64"):
            return False
        if len(args) not in (2, 3):
            return False
        imut_seq: Dict[str, Any] = args[0]
        if not (_is_supported_list(tacc(imut_seq, "type")) and supported_expr(imut_seq)):
            return False
        for extra in args[1:]:
            ekind: str = _type_kind(tacc(extra, "type"))
            if ekind != "int" and ekind != "float":
                return False
            if not supported_expr(extra):
                return False
        return True
    if cmodule == "builtins" and mname == "list.extend":
        # extend copies the argument's members into the receiver with
        # retains inside the runtime composite: both containers are pure
        # borrows and the result is none.
        if symbol != "ps_seq_extend" or len(args) != 2:
            return False
        ext_seq: Dict[str, Any] = args[0]
        ext_oth: Dict[str, Any] = args[1]
        return (
            _is_supported_list(tacc(ext_seq, "type"))
            and _is_supported_list(tacc(ext_oth, "type"))
            and supported_expr(ext_seq)
            and supported_expr(ext_oth)
        )
    if cmodule == "builtins" and mname == "dict.update":
        # The bulk copy retains every str key, str value and object shell
        # it moves inside the runtime; both maps are pure borrows and the
        # result is none.
        if symbol != "ps_map_update" or len(args) != 2:
            return False
        upd_dst: Dict[str, Any] = args[0]
        upd_src: Dict[str, Any] = args[1]
        if _type_kind(tacc(upd_dst, "type")) != "dict" or _type_kind(tacc(upd_src, "type")) != "dict":
            return False
        return supported_expr(upd_dst) and supported_expr(upd_src)
    if cmodule == "builtins" and mname == "dict.delitem":
        # The owning deletion releases the key and value references
        # inside the runtime; the caller's own key reference ends with
        # the call, which the emission's ps_map_del arm already renders.
        # The plain deletion counts exactly when there is nothing to
        # release: key and value both scalar, so the dead row carries no
        # reference and the dense row memory dies with the map shell.
        if len(args) != 2:
            return False
        del_map: Dict[str, Any] = args[0]
        del_key: Dict[str, Any] = args[1]
        if _type_kind(tacc(del_map, "type")) != "dict":
            return False
        if symbol == "ps_map_del_owning":
            return supported_expr(del_map) and supported_expr(del_key)
        if symbol != "ps_map_del":
            return False
        dtype: Dict[str, Any] = tacc(del_map, "type")
        if _type_kind(tacc(dtype, "key")) in {"str", "bytes"}:
            return False
        if _type_kind(tacc(dtype, "value")) in {"str", "bytes", "list", "dict", "set"}:
            return False
        return supported_expr(del_map) and supported_expr(del_key)
    if cmodule == "builtins" and mname in ("list.reverse", "list.sort"):
        # The in-place mutations transfer nothing: the container is a
        # pure borrow and the result is none. They enter the lane so the
        # function's other shapes count; sorted(reverse=True) desugars
        # through exactly this pair.
        if symbol == "ps_seq_reverse":
            if len(args) != 1:
                return False
        elif symbol.startswith("ps_seq_sort_"):
            if len(args) != 2:
                return False
            desc: Dict[str, Any] = args[1]
            if _type_kind(tacc(desc, "type")) != "int" or not supported_expr(desc):
                return False
        else:
            return False
        mut_seq: Dict[str, Any] = args[0]
        return _is_supported_list(tacc(mut_seq, "type")) and supported_expr(mut_seq)
    if cmodule == "builtins" and mname == "sorted":
        # `sorted(xs)` copies through the runtime sort: one argument, the
        # result a fresh list of the input's type whose cells the runtime
        # retains - an owning construction the same shape as the slice.
        if symbol not in ("ps_sorted_i64", "ps_sorted_f64", "ps_sorted_buf"):
            return False
        if len(args) != 1 or not _is_supported_list(tacc(expr, "type")):
            return False
        sort_arg: Dict[str, Any] = args[0]
        return _is_supported_list(tacc(sort_arg, "type")) and supported_expr(sort_arg)
    if cmodule == "builtins" and (mname == "slice" or mname == "list.copy" or mname == "list"):
        # `xs[a:b:c]`, `xs.copy()` and the `list(xs)` conversion are the runtime slice copy: six
        # arguments (value, start, stop, has_start, has_stop, step), the
        # bounds and step int-shaped and the value kind keyed by the
        # symbol. The runtime retains every copied cell, so the result
        # is an owning construction of exactly the input's type.
        if len(args) != 6:
            return False
        if symbol == "ps_seq_slice":
            if not _is_supported_list(tacc(expr, "type")):
                return False
            if tacc(tacc(args[0], "type"), "kind") != "list":
                return False
        else:
            # The str/bytes spellings return through the `_buf_out` ABI,
            # not a plain ptr, so they stay outside until the emission
            # renders that shape.
            return False
        for bound in args[1:]:
            if _type_kind(tacc(bound, "type")) != "int":
                return False
        return all(supported_expr(a) for a in args)
    if cmodule == "builtins" and mname == "list.insert" and symbol == "ps_seq_insert_obj":
        # Object-member mutations count inside the runtime composite; the
        # scalar and buf spellings stay outside the slice until their own
        # counting audit lands.
        if len(args) != 3:
            return False
        seq_a: Dict[str, Any] = args[0]
        idx_a: Dict[str, Any] = args[1]
        val_a: Dict[str, Any] = args[2]
        return (
            _is_supported_list(tacc(seq_a, "type"))
            and _type_kind(tacc(idx_a, "type")) == "int"
            and supported_expr(seq_a)
            and supported_expr(idx_a)
            and supported_expr(val_a)
        )
    if cmodule == "builtins" and mname == "list.pop" and symbol in ("ps_seq_pop_i64", "ps_seq_pop_f64"):
        # The scalar spellings transfer no shell: the result is the popped
        # scalar itself and the container is a pure borrow. The buf
        # spelling's str result needs its own counting audit.
        if len(args) not in (1, 2):
            return False
        pop_seq_s: Dict[str, Any] = args[0]
        if not _is_supported_list(tacc(pop_seq_s, "type")) or not supported_expr(pop_seq_s):
            return False
        if len(args) == 2:
            pop_idx_s: Dict[str, Any] = args[1]
            return _type_kind(tacc(pop_idx_s, "type")) == "int" and supported_expr(pop_idx_s)
        return True
    if (
        cmodule == "builtins"
        and mname == "list.clear"
        and symbol
        in (
            "ps_seq_clear_i64",
            "ps_seq_clear_f64",
            "ps_seq_clear_buf",
            "ps_seq_clear_obj",
        )
    ):
        # In-place drain: the container is a pure borrow, nothing returns,
        # and the runtime walk ends exactly the references the container
        # owned. The scalar spellings release nothing at all.
        if len(args) != 1:
            return False
        clear_seq: Dict[str, Any] = args[0]
        return _is_supported_list(tacc(clear_seq, "type")) and supported_expr(clear_seq)
    if cmodule == "builtins" and mname == "list.pop" and symbol == "ps_seq_pop_obj":
        if len(args) not in (1, 2):
            return False
        pop_seq: Dict[str, Any] = args[0]
        if not _is_supported_list(tacc(pop_seq, "type")) or not supported_expr(pop_seq):
            return False
        if len(args) == 2:
            pop_idx: Dict[str, Any] = args[1]
            return _type_kind(tacc(pop_idx, "type")) == "int" and supported_expr(pop_idx)
        return True
    if cmodule == "builtins" and mname == "int" and _type_kind(tacc(expr, "type")) == "int":
        if symbol == "ps_int_from_bytes" and len(args) == 1:
            text_arg: Dict[str, Any] = args[0]
            return _type_kind(tacc(text_arg, "type")) == "str" and supported_expr(text_arg)
        if symbol == "ps_int_from_base" and len(args) == 2:
            first: Dict[str, Any] = args[0]
            second: Dict[str, Any] = args[1]
            return (
                _type_kind(tacc(first, "type")) == "str"
                and _type_kind(tacc(second, "type")) == "int"
                and supported_expr(first)
                and supported_expr(second)
            )
    if cmodule == "builtins" and mname == "global_get":
        # A module-global read: the key is a str const and the result
        # rides the pointer (`ps_global_get_ptr`) or i64
        # (`ps_global_get_i64`) ABI shapes the `rt:` call already spells.
        # The str/path forms return through a buffer out-param, outside
        # the slice.
        if symbol != "ps_global_get_ptr" and symbol != "ps_global_get_i64":
            return False
        if len(args) != 1:
            return False
        rkind: str = _type_kind(tacc(expr, "type"))
        if symbol == "ps_global_get_i64":
            if rkind != "int":
                return False
        elif rkind in ("int", "float", "bool", "str", "none"):
            return False
        if not supported_type(tacc(expr, "type")):
            return False
        key_arg: Dict[str, Any] = args[0]
        return _type_kind(tacc(key_arg, "type")) == "str" and supported_expr(key_arg)
    return False


def _rt_args_order_ok(args: list[Dict[str, Any]]) -> bool:
    """A top-level str const argument materializes lazily at the call
    instruction; the direct path materializes it at the argument's own
    position. The two orders agree only while every argument after the
    first str const is itself a const (which emits no instructions)."""
    items: list[Dict[str, Any]] = args
    seen: bool = False
    for arg in items:
        akind: str = tacc(arg, "kind")
        atype: Dict[str, Any] = tacc(arg, "type")
        if seen and akind != "const":
            return False
        if akind == "const" and _type_kind(atype) == "str":
            seen = True
    return True


def _rt_call_symbol(cmodule: str, mname: str, expr: Dict[str, Any]) -> str:
    """The `ps_*` symbol an admitted runtime module call lowers to.

    The caller ran `supported_expr` first, so this only picks the
    spelling. `math.sqrt` carries no `symbol` key in the IR (it is not
    an `_abi_call`), so its symbol is written here; a drift is an A/B
    byte-identity failure, not a silent wrong call.
    """
    if cmodule == "math" and mname == "sqrt":
        return "ps_math_sqrt"
    if not thas(expr, "symbol"):
        return ""
    symbol: str = tacc(expr, "symbol")
    if cmodule == "builtins" and mname in ("iter", "iter.seq", "iter.idx", "iter.int_at", "iter.set_idx"):
        return symbol
    if cmodule == "builtins" and mname == "sum":
        return symbol
    if cmodule == "builtins" and mname in ("repeat", "str_repeat"):
        return symbol
    if cmodule == "builtins" and mname == "concat":
        return symbol
    if cmodule == "builtins" and mname == "int":
        return symbol
    if cmodule == "builtins" and mname == "class.is":
        return symbol
    if cmodule == "builtins" and mname.startswith("union."):
        return symbol
    if cmodule == "builtins" and mname == "bytearray":
        return symbol
    if cmodule == "builtins" and mname in ("bytearray.append", "bytearray.clear"):
        return symbol
    if cmodule == "builtins" and mname == "bytearray.setitem":
        return symbol
    if cmodule == "builtins" and mname in ("dict.keys", "dict.values", "dict", "dict.items"):
        return symbol
    if cmodule == "builtins" and mname in ("list.insert", "list.pop", "list.clear"):
        return symbol
    if cmodule == "builtins" and (mname == "slice" or mname == "list.copy" or mname == "list"):
        return symbol
    if cmodule == "builtins" and mname == "sorted":
        return symbol
    if cmodule == "builtins" and mname in ("list.reverse", "list.sort"):
        return symbol
    if cmodule == "builtins" and mname == "dict.delitem":
        return symbol
    if cmodule == "builtins" and mname == "list.delitem":
        return symbol
    if cmodule == "builtins" and mname == "dict.update":
        return symbol
    if cmodule == "builtins" and mname in (
        "min",
        "max",
        "list.extend",
        "list.index",
        "list.count",
        "list.insert",
        "list.remove",
    ):
        return symbol
    if cmodule == "builtins" and mname == "global_get":
        return symbol
    return ""


# The admitted builtin calls, as a name set plus "<name>:<arg-kind>"
# pair set: `len` reads a str's code-point count, `str` renders a scalar
# (a str argument is the identity), `int` converts a float or a str.
_BUILTIN_CALLS = frozenset({"len", "str", "int"})
_BUILTIN_CALL_ARGS = frozenset(
    {"len:str", "str:int", "str:float", "str:bool", "str:str", "int:float", "int:str", "int:bool"}
)

# The admitted `builtins` module calls the `_rt_call_shape` table does
# not cover: each takes one argument and rides the direct emitter's
# `_emit_abi` walk — the `bin`/`hex`/`oct`/`chr` forms return a str
# through the `_buf_out` ABI and `ord` returns an i64 — so the admission
# keys on the callee name plus the argument kind, the result kind is
# checked against `_MODULE_CALL_RESULTS`, and the call carries its
# `ps_*` symbol. `builtins.int` itself rides the `_rt_call_shape` path
# above.
_MODULE_CALLS = frozenset({"bin", "hex", "oct", "chr", "ord"})
_MODULE_CALL_ARGS = frozenset({"bin:int", "hex:int", "oct:int", "chr:int", "ord:str"})
_MODULE_CALL_RESULTS = {"bin": "str", "hex": "str", "oct": "str", "chr": "str", "ord": "int"}


def _supported_builtin_call(name: str, expr: Dict[str, Any]) -> bool:
    """The slice test for one admitted builtin call (`len`/`str`/`int`)."""
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if len(args) != 1:
        return False
    arg: Dict[str, Any] = args[0]
    atyp: Dict[str, Any] = tacc(arg, "type")
    akind: str = tacc(atyp, "kind")
    if f"{name}:{akind}" not in _BUILTIN_CALL_ARGS:
        return False
    return supported_expr(arg)


def _supported_module_call(expr: Dict[str, Any]) -> bool:
    """The slice test for one admitted `builtins` module call.

    The abi path needs the runtime symbol the IR resolved onto the call
    record; without it there is no spelling to emit.
    """
    callee: Dict[str, Any] = tacc(expr, "callee")
    name: str = tacc(callee, "name")
    if not thas(expr, "symbol"):
        return False
    args: list[Dict[str, Any]] = tacc(expr, "args")
    if len(args) != 1:
        return False
    arg: Dict[str, Any] = args[0]
    atyp: Dict[str, Any] = tacc(arg, "type")
    akind: str = tacc(atyp, "kind")
    if f"{name}:{akind}" not in _MODULE_CALL_ARGS:
        return False
    expected: str = _MODULE_CALL_RESULTS[name]
    rkind: str = _type_kind(tacc(expr, "type"))
    if rkind != expected:
        return False
    return supported_expr(arg)


def _supported_binary(expr: Dict[str, Any]) -> bool:
    typ: Dict[str, Any] = tacc(expr, "type")
    tkind: str = tacc(typ, "kind")
    op: str = tacc(expr, "op")
    if tkind == "str":
        if op != "+":
            return False
    elif tkind == "int":
        if op not in _W_BINOPS and op not in _W_HELPER_OPS:
            return False
    elif tkind == "float":
        if op not in _D_BINOPS and op not in _D_HELPER_OPS:
            return False
    elif tkind == "bool" and op in ("&", "|", "^"):
        # The MIR op vocabulary carries bitwise ops only as i64 word ops.
        # Keep bool bitwise in the adapter/direct lane until bool-shaped ops
        # land; admitting it here reaches emission and fails the compile.
        return False
    else:
        return False
    left: Dict[str, Any] = tacc(expr, "left")
    ltyp: Dict[str, Any] = tacc(left, "type")
    lkind: str = tacc(ltyp, "kind")
    if lkind not in ("int", "float", "bool", "str"):
        return False
    right: Dict[str, Any] = tacc(expr, "right")
    rtyp: Dict[str, Any] = tacc(right, "type")
    rkind: str = tacc(rtyp, "kind")
    if lkind != rkind:
        return False
    return supported_expr(left) and supported_expr(right)


def _supported_compare(expr: Dict[str, Any]) -> bool:
    op: str = tacc(expr, "op")
    left: Dict[str, Any] = tacc(expr, "left")
    ltyp: Dict[str, Any] = tacc(left, "type")
    lkind: str = tacc(ltyp, "kind")
    right: Dict[str, Any] = tacc(expr, "right")
    rtyp: Dict[str, Any] = tacc(right, "type")
    rkind: str = tacc(rtyp, "kind")
    if lkind != rkind:
        return False
    if lkind == "str":
        # The str slice compares through the `ps_str_cmp` helper copy;
        # the six ordering/equality predicates all ride the same call.
        if op not in ("==", "!=", "<", "<=", ">", ">="):
            return False
        return supported_expr(left) and supported_expr(right)
    if lkind == "class" and op in ("==", "!="):
        # A user class without __eq__ compares by identity. The standard
        # value classes spell the same node shape for structural compares,
        # so they stay outside this pointer-equality slice.
        name = str(tget(ltyp, "name"))
        if name == str(tget(rtyp, "name")) and name not in COMPARE_CLASSES and name not in {"Path", "TimeZone"}:
            return supported_expr(left) and supported_expr(right)
        return False
    if op not in _W_CMPOPS:
        return False
    if lkind not in ("int", "float", "bool"):
        return False
    return supported_expr(left) and supported_expr(right)


def _supported_contains(expr: Dict[str, Any]) -> bool:
    """The slice test for one `in`/`not in` containment expression.

    Only the str hay/needle pair lowers: the direct path's
    `ps_str_find` sequence is the one the MIR helper copy renders.
    """
    typ: Dict[str, Any] = tacc(expr, "type")
    tkind: str = tacc(typ, "kind")
    if tkind != "bool":
        return False
    hay: Dict[str, Any] = tacc(expr, "hay")
    needle: Dict[str, Any] = tacc(expr, "needle")
    haytype: Dict[str, Any] = tacc(hay, "type")
    haykind: str = tacc(haytype, "kind")
    ntype: Dict[str, Any] = tacc(needle, "type")
    nkind: str = tacc(ntype, "kind")
    if haykind == "dict":
        # A dict membership test: the needle kind must match the dict's
        # key type and the dict type must stay inside the slice.
        if not supported_type(haytype):
            return False
        if nkind != _type_kind(tacc(haytype, "key")):
            return False
        return supported_expr(hay) and supported_expr(needle)
    if haykind == "list":
        # A sequence membership test (the set shapes included: sets are
        # list-typed with the set flag): the runtime scan/index helpers
        # cover scalar and str elements.
        elem: Dict[str, Any] = tacc(haytype, "elem")
        if elem is None:
            return False
        ekind: str = tacc(elem, "kind")
        if ekind not in ("int", "float", "str", "bytes"):
            return False
        if nkind != ekind:
            return False
        return supported_expr(hay) and supported_expr(needle)
    if haykind != "str" or nkind != "str":
        return False
    return supported_expr(hay) and supported_expr(needle)


def supported_stmt(stmt: Dict[str, Any]) -> bool:
    """The slice test for one statement, recursive into nested bodies."""
    kind: str = tacc(stmt, "kind")
    if kind not in _STMT_KINDS:
        return False
    if kind == "assign":
        # A None-typed value lowers to nothing (the None singleton has no
        # runtime value): a const or a name read assigns nothing. A
        # None-typed call is the void-call form: it lowers when its callee
        # is in the slice (the module-level callee test runs later).
        value: Dict[str, Any] = tacc(stmt, "value")
        vtyp: Dict[str, Any] = tacc(value, "type")
        vkind: str = tacc(vtyp, "kind")
        if vkind == "none":
            vnode: str = tacc(value, "kind")
            if vnode == "const" or vnode == "name":
                return True
            if vnode == "call":
                return _supported_call(value)
            return False
        return supported_expr(value)
    if kind == "expr":
        # The direct path skips a None const expression statement, so the
        # slice admits it and lowers to nothing; a None-typed call is the
        # void-call form; anything else is a value expression the walk has
        # to cover. A bare str const is the exception inside "anything
        # else": the direct path materializes it (a `string_value` global
        # plus the insertvalue sequence) even though the value is
        # discarded, and the MIR lane emits no instruction for a const,
        # so admitting it would drop those lines and shift every later
        # `@ps.str.N` index.
        expr: Dict[str, Any] = tacc(stmt, "expr")
        etyp: Dict[str, Any] = tacc(expr, "type")
        ekind: str = tacc(etyp, "kind")
        if ekind == "none":
            enode: str = tacc(expr, "kind")
            if enode == "const":
                return True
            if enode == "call":
                return _supported_call(expr)
            return False
        if ekind == "str":
            str_node: str = tacc(expr, "kind")
            if str_node == "const":
                return False
        return supported_expr(expr)
    if kind == "return":
        # A `None`-typed return lowers to a void `MIR_RET`; the body walk
        # skips the None const the IR carries (`return None` and bare
        # `return` lower to the same node). A None-typed call as the
        # returned value is a void call followed by the void ret.
        rvalue: Dict[str, Any] = tacc(stmt, "value")
        rtyp: Dict[str, Any] = tacc(rvalue, "type")
        rkind: str = tacc(rtyp, "kind")
        if rkind == "none":
            rnode: str = tacc(rvalue, "kind")
            if rnode == "const" or rnode == "name":
                return True
            if rnode == "call":
                return _supported_call(rvalue)
            return False
        return supported_expr(rvalue)
    if kind == "setitem":
        container: Dict[str, Any] = tacc(stmt, "container")
        index_node: Dict[str, Any] = tacc(stmt, "index")
        item_value: Dict[str, Any] = tacc(stmt, "value")
        ckind: str = _type_kind(tacc(container, "type"))
        if ckind == "dict":
            # A dict store: the key kind must match the dict's key type
            # and the stored value must stay inside the slice's types.
            ctype: Dict[str, Any] = tacc(container, "type")
            if not supported_type(ctype):
                return False
            if _type_kind(tacc(index_node, "type")) != _type_kind(tacc(ctype, "key")):
                return False
            if not supported_type(tacc(item_value, "type")):
                return False
            return supported_expr(container) and supported_expr(index_node) and supported_expr(item_value)
        if not _is_supported_list(tacc(container, "type")):
            return False
        itype: Dict[str, Any] = tacc(index_node, "type")
        ikind: str = tacc(itype, "kind")
        if ikind != "int" or not supported_type(tacc(item_value, "type")):
            return False
        return supported_expr(container) and supported_expr(index_node) and supported_expr(item_value)
    if kind == "setattr":
        # A field write on a tuple-class value: the object must be an
        # in-slice class and the stored value's type one the attr ops
        # carry (the field record's type matches it; the IR verified).
        object_node: Dict[str, Any] = tacc(stmt, "object")
        otyp: Dict[str, Any] = tacc(object_node, "type")
        if not _is_supported_class(otyp):
            return False
        value_node: Dict[str, Any] = tacc(stmt, "value")
        if not _supported_field_type(tacc(value_node, "type")):
            return False
        return supported_expr(object_node) and supported_expr(value_node)
    if kind == "if":
        if not supported_expr(tacc(stmt, "cond")):
            return False
        then_body: list[Dict[str, Any]] = tacc(stmt, "then")
        for s in then_body:
            if not supported_stmt(s):
                return False
        else_body: list[Dict[str, Any]] = tacc(stmt, "else")
        for s in else_body:
            if not supported_stmt(s):
                return False
        return True
    if kind == "while":
        # The condition is a scalar compare or bool: a `MIR_BR` reads an
        # i1, which a compare or a bool name/const already is. The body
        # is leaf statements; a `while ... else` stays out of the slice
        # (the desugared shape carries no `orelse` key on the while, so
        # an else on the source loop never reaches this walk).
        if not supported_expr(tacc(stmt, "cond")):
            return False
        body: list[Dict[str, Any]] = tacc(stmt, "body")
        for s in body:
            if not supported_stmt(s):
                return False
        return True
    if kind == "raise":
        # The raises the slice covers: `range`'s zero-step check, the
        # iterator cursor exhaustion signal and the optional-cell guards
        # (`AssertionError` and `StopIteration` bare, `AttributeError`
        # with a str const message — the `_opt_payload` shape). Each ends
        # its block through `ps_raise_code`/`ps_raise_msg`, the way the
        # direct path's `emit_raise` does. The absence reads spell "not
        # present" (`_nd_key` drops a None message/cause and a
        # non-raising reraise), spelled as membership tests to keep `Any`
        # out of the locals.
        exc: str = tacc(stmt, "exc")
        if exc not in {"ValueError", "AssertionError", "AttributeError", "StopIteration"}:
            return False
        raw_message: Dict[str, Any] | None = None
        if thas(stmt, "message"):
            raw_message = tacc(stmt, "message")
        if raw_message is not None:
            if exc != "AttributeError":
                return False
            mnode: str = tacc(raw_message, "kind")
            mtyp: Dict[str, Any] = tacc(raw_message, "type")
            if mnode != "const" or _type_kind(mtyp) != "str":
                return False
        elif exc == "AttributeError":
            return False
        if thas(stmt, "cause"):
            cause: Dict[str, Any] | None = tacc(stmt, "cause")
            if cause is not None:
                return False
        if thas(stmt, "reraise"):
            reraise: bool = tacc(stmt, "reraise")
            if reraise:
                return False
        return True
    if kind == "try":
        # The try body is outlined by the direct path's `ps.try.N`
        # function, which the splice leaves untouched, so the body itself
        # is not slice-checked here. What the callsite emits is: the env
        # pack, the `ps_try_call`, the flow/exception probes, the handler
        # match and bodies (plain try), or the `fin.*` dispatch plus
        # `finalbody` at three outcome sites (E2 finally desugar). Those
        # are the parts this arm checks.
        finalbody: list[Dict[str, Any]] = _mir_items(stmt, "finalbody")
        if finalbody:
            # E2: body+handlers+orelse+flags ride the inner try inside
            # the outline; only `finalbody` emits at the callsite, once
            # per outcome, so only it must be in the slice.
            for s in finalbody:
                if not supported_stmt(s):
                    return False
            return True
        orelse_body: list[Dict[str, Any]] = _mir_items(stmt, "orelse")
        if orelse_body:
            return False
        for flag in ("brk", "cont"):
            if thas(stmt, flag) and tacc(stmt, flag) is not None:
                return False
        handlers: list[Dict[str, Any]] = _mir_items(stmt, "handlers")
        for handler in handlers:
            if not _supported_try_handler(handler):
                return False
            for s in _mir_items(handler, "body"):
                if not supported_stmt(s):
                    return False
        return True
    return True


def _supported_try_handler(handler: Dict[str, Any]) -> bool:
    """The handler-match shape the slice lowers: one builtin-name `ps_exc_isa`.

    Mirrors `_exc_match`'s accounting for the admitted subset: a bare
    handler folds to `true`, an `excslot` binds `ps_exc_current` (a slot
    type the slice does not carry), each resolvable name contributes one
    `ps_exc_isa` check, each `codes` entry at or above `USER_EXC_BASE`
    contributes an `icmp eq` the slice does not carry, and several checks
    fold through `or`. The slice admits exactly one name check and no
    user-code checks.
    """
    if thas(handler, "bare") and tacc(handler, "bare"):
        return False
    if thas(handler, "excslot") and tacc(handler, "excslot") is not None:
        return False
    checks: int = 0
    names: list[str] = _mir_items(handler, "exc")
    for name in names:
        if name in _MIR_EXC:
            checks = checks + 1
    codes: list[int] = _mir_items(handler, "codes")
    for code in codes:
        if code >= _MIR_USER_EXC_BASE:
            return False
    return checks == 1


def _mir_items(node: Dict[str, Any], key: str) -> list[Dict[str, Any]]:
    """A list field of an IR record, or [] when absent (the `_items`
    spelling, kept local per the closed import table)."""
    if not thas(node, key):
        return []
    items: list[Dict[str, Any]] = tacc(node, key)
    return items


def supported_fn(fn: Dict[str, Any]) -> bool:
    """The slice test for one function: scalar params, scalar or None return, in-slice body."""
    if thas(fn, "env"):
        env: str = tacc(fn, "env")
        if env is not None:
            return False
    rt: Dict[str, Any] = tacc(fn, "returnType")
    rtk: str = tacc(rt, "kind")
    if rtk != "none" and not supported_type(rt):
        return False
    params: list[Dict[str, Any]] = tacc(fn, "params")
    for param in params:
        if not supported_type(tacc(param, "type")):
            return False
    locals_list: list[Dict[str, Any]] = tacc(fn, "locals")
    for local in locals_list:
        ltyp: Dict[str, Any] = tacc(local, "type")
        lk: str = tacc(ltyp, "kind")
        if lk != "none" and not supported_type(ltyp):
            return False
    body: list[Dict[str, Any]] = tacc(fn, "body")
    for stmt in body:
        if not supported_stmt(stmt):
            return False
    return True


def supported_module_fn(
    fn: Dict[str, Any], callees: Dict[str, Dict[str, Any]], module_fns: Dict[str, Dict[str, Any]]
) -> bool:
    """The module-level slice test: `supported_fn` plus the callee checks.

    A call the body walk admits names a same-module function; here the
    callee must itself be a plain module-level user function in the
    slice, with an arity matching the call — or a name `module_fns`
    does not define at all (a fenced sibling the IR still references,
    which has no callee record to check). The checks are pairwise
    (call site against the callee's record), so a call to a function
    that would lower clean but is out of the slice by its own shape
    (a float param, an env) keeps the caller out too.
    """
    if not supported_fn(fn):
        return False
    body: list[Dict[str, Any]] = tacc(fn, "body")
    return _calls_in_slice(body, callees, module_fns)


def _calls_in_slice(
    stmts: list[Dict[str, Any]], callees: Dict[str, Dict[str, Any]], module_fns: Dict[str, Dict[str, Any]]
) -> bool:
    """Every call nested in `stmts` names an in-slice callee with a
    matching arity. `callees` is the admitted set, which may contain the
    caller itself: the module-level fixpoint admits recursion cycles
    (f calls f, or f and g calling each other), and a self-call reads the
    caller's own record for the arity check. `module_fns` is every
    function the module defines: a call naming a name outside it is the
    non-module callee the slice admits."""
    for stmt in stmts:
        if not _calls_in_slice_stmt(stmt, callees, module_fns):
            return False
    return True


def _calls_in_slice_stmt(
    stmt: Dict[str, Any], callees: Dict[str, Dict[str, Any]], module_fns: Dict[str, Dict[str, Any]]
) -> bool:
    kind: str = tacc(stmt, "kind")
    if kind == "assign":
        value: Dict[str, Any] = tacc(stmt, "value")
        return _calls_in_slice_expr(value, callees, module_fns)
    if kind == "expr":
        expr: Dict[str, Any] = tacc(stmt, "expr")
        return _calls_in_slice_expr(expr, callees, module_fns)
    if kind == "return":
        rvalue: Dict[str, Any] = tacc(stmt, "value")
        return _calls_in_slice_expr(rvalue, callees, module_fns)
    if kind == "setitem":
        set_container: Dict[str, Any] = tacc(stmt, "container")
        set_index: Dict[str, Any] = tacc(stmt, "index")
        set_value: Dict[str, Any] = tacc(stmt, "value")
        if not _calls_in_slice_expr(set_container, callees, module_fns):
            return False
        if not _calls_in_slice_expr(set_index, callees, module_fns):
            return False
        return _calls_in_slice_expr(set_value, callees, module_fns)
    if kind == "setattr":
        set_object: Dict[str, Any] = tacc(stmt, "object")
        set_value = tacc(stmt, "value")
        if not _calls_in_slice_expr(set_object, callees, module_fns):
            return False
        return _calls_in_slice_expr(set_value, callees, module_fns)
    if kind == "if":
        if not _calls_in_slice_expr(tacc(stmt, "cond"), callees, module_fns):
            return False
        then_body: list[Dict[str, Any]] = tacc(stmt, "then")
        for s in then_body:
            if not _calls_in_slice_stmt(s, callees, module_fns):
                return False
        else_body: list[Dict[str, Any]] = tacc(stmt, "else")
        for s in else_body:
            if not _calls_in_slice_stmt(s, callees, module_fns):
                return False
        return True
    if kind == "while":
        if not _calls_in_slice_expr(tacc(stmt, "cond"), callees, module_fns):
            return False
        body: list[Dict[str, Any]] = tacc(stmt, "body")
        for s in body:
            if not _calls_in_slice_stmt(s, callees, module_fns):
                return False
        return True
    if kind == "try":
        # Only the callsite parts can carry MIR calls: the try body rides
        # the direct-emitted outline. A finally desugar puts everything
        # but `finalbody` inside the outline; a plain try puts the
        # handler bodies (and `orelse`, fenced above) at the callsite.
        finalbody: list[Dict[str, Any]] = _mir_items(stmt, "finalbody")
        if finalbody:
            return _calls_in_slice(finalbody, callees, module_fns)
        for handler in _mir_items(stmt, "handlers"):
            if not _calls_in_slice(_mir_items(handler, "body"), callees, module_fns):
                return False
        return _calls_in_slice(_mir_items(stmt, "orelse"), callees, module_fns)
    return True


def _calls_in_slice_expr(
    expr: Dict[str, Any], callees: Dict[str, Dict[str, Any]], module_fns: Dict[str, Dict[str, Any]]
) -> bool:
    kind: str = tacc(expr, "kind")
    if kind == "call":
        callee: Dict[str, Any] = tacc(expr, "callee")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        for arg in args:
            if not _calls_in_slice_expr(arg, callees, module_fns):
                return False
        ckind: str = tacc(callee, "kind")
        if ckind != "function":
            # `len(list)` and `list.append` are runtime-helper calls the
            # emitter renders directly; they have no same-module callee to
            # admit.
            return True
        name: str = tacc(callee, "name")
        ckind: str = tacc(callee, "kind")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        if ckind == "builtin" and name == "print":
            # The void builtin form: no module-level callee to check, only
            # the arguments' own shape.
            for arg in args:
                if not _calls_in_slice_expr(arg, callees, module_fns):
                    return False
            return True
        target: Dict[str, Any] | None = callees.get(name)
        if target is None:
            # A call to a name no function of this module defines (a
            # fenced sibling the IR still references): there is no
            # callee record to check, so the call rides the lane. A
            # name the module does define but the slice rejected keeps
            # the caller out through the fixpoint.
            return name not in module_fns
        params: list[Dict[str, Any]] = tacc(target, "params")
        if len(args) != len(params):
            return False
        return True
    if kind == "binary":
        if not _calls_in_slice_expr(tacc(expr, "left"), callees, module_fns):
            return False
        return _calls_in_slice_expr(tacc(expr, "right"), callees, module_fns)
    if kind == "compare":
        if not _calls_in_slice_expr(tacc(expr, "left"), callees, module_fns):
            return False
        return _calls_in_slice_expr(tacc(expr, "right"), callees, module_fns)
    if kind == "unary":
        return _calls_in_slice_expr(tacc(expr, "operand"), callees, module_fns)
    if kind == "cast":
        return _calls_in_slice_expr(tacc(expr, "value"), callees, module_fns)
    if kind == "list":
        elems: list[Dict[str, Any]] = tacc(expr, "elems")
        for elem in elems:
            if not _calls_in_slice_expr(elem, callees, module_fns):
                return False
        return True
    if kind == "subscript":
        if not _calls_in_slice_expr(tacc(expr, "value"), callees, module_fns):
            return False
        return _calls_in_slice_expr(tacc(expr, "index"), callees, module_fns)
    if kind == "attr":
        return _calls_in_slice_expr(tacc(expr, "value"), callees, module_fns)
    if kind == "contains":
        if not _calls_in_slice_expr(tacc(expr, "hay"), callees, module_fns):
            return False
        return _calls_in_slice_expr(tacc(expr, "needle"), callees, module_fns)
    return True


def _is_str_const(expr: Dict[str, Any]) -> bool:
    """A str const node: the map cell stashes it as a `%ps.buf` prefix."""
    ekind: str = tacc(expr, "kind")
    if ekind != "const":
        return False
    etyp: Dict[str, Any] = tacc(expr, "type")
    return _type_kind(etyp) == "str"


def _elem_size(typ: Dict[str, Any]) -> int:
    kind: str = tacc(typ, "kind")
    if kind in ("int", "float"):
        return 8
    if kind in ("str", "bytes"):
        return 16
    if kind == "bool":
        return 1
    return 8


def _param_tag(kind: str) -> int:
    if kind == "float":
        return MIR_D
    if kind == "bool":
        return MIR_B
    if kind in ("str", "bytes"):
        return MIR_S
    if (
        kind == "list"
        or kind == "dict"
        or kind == "class"
        or kind == "union"
        or kind == "buffer"
        or kind == "iter"
        or kind == "bytearray"
    ):
        return MIR_P
    return MIR_W


def _fn_result_tag(fn: Dict[str, Any]) -> int:
    rt: Dict[str, Any] = tacc(fn, "returnType")
    kind: str = tacc(rt, "kind")
    if kind == "none":
        return MIR_VOID
    return _param_tag(kind)


def _mir_used_names(body: list[Dict[str, Any]]) -> Dict[str, int]:
    """Every local name an IR fragment reads or writes, as a set-dict.

    A line-for-line port of the direct emitter's `_used_names`: the try
    env pack must name the same slots in the same sorted order, so the
    walk keeps the same shapes (`name` expressions add `id`, assignments
    add `target`, `for`/`with` add `target`, handler records add their
    `excslot`) and the same skip list. Anything unrecognized contributes
    nothing, matching the direct walk's missed-slot behavior.
    """
    names: Dict[str, int] = {}
    stack: list[Any] = list(body)
    while stack:
        node: Any = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict) and not hasattr(node, "__dataclass_fields__"):
            continue
        kind: str | None = None
        if thas(node, "kind"):
            kind = tacc(node, "kind")
        if kind == "name":
            names[tacc(node, "id")] = 1
            continue
        if kind == "assign" or kind == "annassign" or kind == "augassign":
            names[tacc(node, "target")] = 1
        elif kind == "for" or kind == "with":
            target_name: str = ""
            if thas(node, "target"):
                target_name = tacc(node, "target")
            tset(names, target_name, 1)
        elif kind is None and thas(node, "excslot"):
            # An except handler: its excslot stores the bound record at
            # the callsite, so the slot must be packed even when no
            # statement names it.
            slot: str | None = None
            if tacc(node, "excslot") is not None:
                slot = tacc(node, "excslot")
            if slot is not None:
                tset(names, slot, 1)
        for key, value in titems(node):
            if (key == "target" or key == "id" or key == "excslot") and isinstance(value, str):
                continue
            if tisnode(value) or isinstance(value, list):
                stack.append(value)
    if thas(names, ""):
        del names[""]
    return names


def _mir_written_names(body: list[Dict[str, Any]]) -> Dict[str, int]:
    """Every local name an IR fragment writes, as a set-dict.

    The write-only twin of `_mir_used_names`: assignment targets, loop
    and with targets, and handler excslots. The try env capture analysis
    needs the distinction because the outline's writes are invisible
    bare stores to the parent's counting while its reads are harmless
    borrows. The walk is deliberately conservative — comprehension and
    nested-scope targets count as writes of a same-named outer slot —
    because over-exclusion leaks where under-exclusion corrupts.
    """
    names: Dict[str, int] = {}
    stack: list[Any] = list(body)
    while stack:
        node: Any = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict) and not hasattr(node, "__dataclass_fields__"):
            continue
        kind: str | None = None
        if thas(node, "kind"):
            kind = tacc(node, "kind")
        if kind == "assign" or kind == "annassign" or kind == "augassign":
            names[tacc(node, "target")] = 1
        elif kind == "for" or kind == "with":
            target_name: str = ""
            if thas(node, "target"):
                target_name = tacc(node, "target")
            tset(names, target_name, 1)
        elif kind is None and thas(node, "excslot"):
            slot: str | None = None
            if tacc(node, "excslot") is not None:
                slot = tacc(node, "excslot")
            if slot is not None:
                tset(names, slot, 1)
        for key, value in titems(node):
            if (key == "target" or key == "id" or key == "excslot") and isinstance(value, str):
                continue
            if tisnode(value) or isinstance(value, list):
                stack.append(value)
    if thas(names, ""):
        del names[""]
    return names


def _mir_owned_write_names(body: list[Dict[str, Any]]) -> Dict[str, int]:
    """Names whose every outline write is a fresh display construction.

    The write-capture copy-out transfer is sound only when the outline's
    final value carries an owned construction reference. A borrowed write
    would make the parent adopt a reference nobody transferred, and a read
    inside the unchecked outline could escape the object where the parent's
    scan cannot see it. This walk is therefore deliberately narrow: plain
    assignments of list/dict displays qualify, every other write form is
    unknown, and any read of the name inside the fragment disqualifies it.
    """
    writes: Dict[str, list[Dict[str, Any]]] = {}
    unknown: Dict[str, int] = {}
    reads: Dict[str, int] = {}
    stack: list[Any] = list(body)
    while stack:
        node: Any = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict) and not hasattr(node, "__dataclass_fields__"):
            continue
        kind: str | None = None
        if thas(node, "kind"):
            kind = tacc(node, "kind")
        if kind == "assign":
            target: str = tacc(node, "target")
            value: Dict[str, Any] = tacc(node, "value")
            writes.setdefault(target, []).append(value)
        elif kind == "annassign" or kind == "augassign":
            tset(unknown, tacc(node, "target"), 1)
        elif kind == "for" or kind == "with":
            target_name: str = ""
            if thas(node, "target"):
                target_name = tacc(node, "target")
            tset(unknown, target_name, 1)
        elif kind == "name":
            tset(reads, tacc(node, "id"), 1)
        elif kind is None and thas(node, "excslot"):
            slot: str | None = None
            if tacc(node, "excslot") is not None:
                slot = tacc(node, "excslot")
            if slot is not None:
                tset(unknown, slot, 1)
        for key, value in titems(node):
            if (key == "target" or key == "id" or key == "excslot") and isinstance(value, str):
                continue
            if tisnode(value) or isinstance(value, list):
                stack.append(value)
    owned: Dict[str, int] = {}
    for name, values in writes.items():
        if thas(unknown, name) or thas(reads, name) or not values:
            continue
        fresh = True
        for value in values:
            if tacc(value, "kind") not in {"list", "dict"}:
                fresh = False
        if fresh:
            tset(owned, name, 1)
    return owned


def _mir_node_cost(node: Any) -> int:
    """Outline count one IR node contributes, recursing lists and dicts."""
    if isinstance(node, list):
        return _mir_list_cost(node)
    if node.__class__ is IrNode:
        # Typed fast path: every IrNode carries a kind, and the children sit
        # in the instance dict - summing them directly skips the per-field
        # key translation of the generic spelling (the hot walk at scale).
        if node.kind == "try":
            return _mir_try_cost(node)
        total: int = 0
        for value in node.__dict__.values():
            if isinstance(value, (dict, list)) or hasattr(value, "__dataclass_fields__"):
                total = total + _mir_node_cost(value)
        return total
    if not isinstance(node, dict) and not hasattr(node, "__dataclass_fields__"):
        return 0
    if thas(node, "kind"):
        return _mir_stmt_cost(node)
    total = 0
    for _key, value in titems(node):
        total = total + _mir_node_cost(value)
    return total


def _mir_list_cost(items: list[Dict[str, Any]]) -> int:
    total: int = 0
    for item in items:
        total = total + _mir_node_cost(item)
    return total


def _mir_stmt_cost(stmt: Dict[str, Any]) -> int:
    """Outline count one statement contributes when the direct emitter
    walks it, in any function context (callsite or inside an outline)."""
    if tacc(stmt, "kind") == "try":
        return _mir_try_cost(stmt)
    total: int = 0
    for _key, value in titems(stmt):
        total = total + _mir_node_cost(value)
    return total


def _mir_try_cost(stmt: Dict[str, Any]) -> int:
    """The `ps.try.N` outlines one try statement consumes.

    A plain try outlines its body once; the handler and `orelse`
    callsites can hide further trys, all counted by `_mir_inner_cost`. A
    finally desugar wraps body+handlers+orelse in an inner try inside one
    outline (two outlines plus the inner's own nested cost) and emits
    `finalbody` at three outcome sites, so a try inside `finalbody`
    outlines three times. Dead code after a terminator is counted anyway:
    the approximation only ever shifts later names in shapes the slice
    does not admit.
    """
    cost: int = 1
    finalbody: list[Dict[str, Any]] = _mir_items(stmt, "finalbody")
    inner: int = _mir_inner_cost(stmt)
    if finalbody:
        cost = cost + 1 + inner + 3 * _mir_list_cost(finalbody)
    else:
        cost = cost + inner
    return cost


def _mir_inner_cost(stmt: Dict[str, Any]) -> int:
    """The nested-try cost inside a try's body, handler bodies and
    `orelse`: everything but the try's own outline and `finalbody`."""
    total: int = _mir_list_cost(_mir_items(stmt, "body"))
    handlers: list[Dict[str, Any]] = _mir_items(stmt, "handlers")
    for handler in handlers:
        total = total + _mir_list_cost(_mir_items(handler, "body"))
    total = total + _mir_list_cost(_mir_items(stmt, "orelse"))
    return total


class _FnLowerer:
    """One function's body walk. Slots and the builder live here.

    The field table is spelled as class-level bare annotations: the census
    lowerer collects fields from the `__init__` body, but its AnnAssign
    statement shape is not lowered, so a `self.x: T = ...` assignment fences
    every later `self.x` read. The bare-name form registers the field
    without a statement to lower.
    """

    fn: Dict[str, Any]
    builder: MirBuilder
    slots: Dict[str, int]
    local_types: Dict[str, str]
    slot_vids: Dict[str, int]
    # The value each name currently holds, as (block id, value id): the
    # block id scopes the entry to the block that produced it, so a read
    # in a later block (a join, a loop header, a try arm) still loads
    # the slot. Within one block a store or a slot-read copy records the
    # live value here and later reads reuse it directly instead of
    # emitting one `MIR_COPY` per read.
    slot_vals: Dict[str, tuple[int, int]]
    # The admitted callee records, keyed by the callee name the IR's
    # `function` callee carries. A call lowers only when its name is here
    # (`supported_module_fn` guaranteed it for in-slice bodies).
    callees: Dict[str, Dict[str, Any]]
    # Every function name the module defines, admitted or not. A call
    # naming a name outside this table is the admitted non-module
    # callee (a fenced sibling); `None` keeps the strict spelling for
    # `lower_function` callers that pass no module context.
    module_fns: Dict[str, Dict[str, Any]] | None
    # The direct emitter's label counter: `fresh()` hands out one number
    # per label, in statement pre-order. The lowerer reserves the same
    # numbers so the emitted labels land on the direct path's.
    next_label: int
    # The instruction index of each block's terminator, keyed by block
    # id. A forward jump's operand is rewritten once the block it names
    # opens, and the terminator is the block's last instruction.
    block_terminator: Dict[int, int]
    # The direct emitter's `ps.try.N` counter for this function: the
    # module walk seeds it with the outlines every earlier function
    # consumed, and each `emit_try` advances it by the try's whole
    # outline cost (`_mir_try_cost`), so a callsite try names the same
    # `ps.try.N` the direct path's `_emit_outline` minted.
    next_outline: int

    def __init__(
        self,
        fn: Dict[str, Any],
        callees: Dict[str, Dict[str, Any]],
        outline_base: int = 0,
        module_fns: Dict[str, Dict[str, Any]] | None = None,
    ) -> None:
        self.fn = fn
        self.builder = MirBuilder(tacc(fn, "name"))
        self.callees = callees
        self.module_fns = module_fns
        self.slots = {}
        self.local_types = {}
        self.slot_vids = {}
        self.slot_vals = {}
        self.next_label = 0
        self.block_terminator = {}
        self.next_outline = outline_base

    def patch_jmp(self, bid: int, target: int) -> None:
        """Point block `bid`'s forward `MIR_JMP` at `target`.

        The direct emitter allocates its labels lazily (`fresh` at the
        line that emits the jump), so a nested `if` shifts the block ids
        a precomputed forward jump would name. The lowerer emits the jump
        with a placeholder and rewrites the operand, and the block's
        successor edge, once the target's id is final.
        """
        fn = self.builder.fn
        i: int = self.block_terminator[bid]
        tset(fn.arg1, i, target)
        self.builder.patch_succ1(bid, target)

    def patch_br_false(self, bid: int, target: int) -> None:
        """Point block `bid`'s `MIR_BR` false edge at `target`.

        The header of an `if` or `while` names its join or exit block
        before the arm lowers; a nested `if` inside the arm shifts the
        construction-order id, so the edge is rewritten once the target's
        id is final.
        """
        fn = self.builder.fn
        i: int = self.block_terminator[bid]
        tset(fn.arg2, i, target)
        self.builder.patch_succ2(bid, target)

    def patch_br_true(self, bid: int, target: int) -> None:
        """Point block `bid`'s `MIR_BR` true edge at `target`.

        The try callsite's `leave`/`susp` probes branch to blocks whose
        ids are only final once the outcome arms lower, the same forward
        edge `patch_br_false` covers on the other side.
        """
        self.builder.patch_succ1(bid, target)

    def _record_terminator(self) -> None:
        """Note the current block's terminator index.

        The builder's `emit_jmp`/`emit_br` do not return the instruction
        index, so the index is the last one appended.
        """
        bid = self.builder.current_bid()
        if bid < 0:
            raise MirLowerError("no open block to terminate")
        tset(self.block_terminator, bid, len(self.builder.fn.ops) - 1)

    def reserve_label(self) -> int:
        """Reserve the next direct-path label number.

        The direct emitter's `fresh()` increments its counter before it
        returns the label, so the first label is 1. The entry block has
        no label.
        """
        self.next_label = self.next_label + 1
        return self.next_label

    def run(self) -> MirFunction:
        builder: MirBuilder = self.builder
        builder.set_result(_fn_result_tag(self.fn))
        # Parameters first, in IR order: their value ids seed the space the
        # body reads. The IR mirrors each parameter into `locals`, so the
        # locals walk skips the names the params already took.
        params: list[Dict[str, Any]] = tacc(self.fn, "params")
        for param in params:
            ptyp: Dict[str, Any] = tacc(param, "type")
            pname: str = tacc(param, "name")
            pk: str = tacc(ptyp, "kind")
            tset(self.slots, pname, builder.add_param(_param_tag(pk)))
        # Every name (parameters included) gets one slot value id, in
        # locals order: the id the emitter renders as an alloca, stores
        # write, and pre-store reads load from. Parameters keep their
        # parameter ids for the prologue store; the slot id is the memory.
        fn_locals: list[Dict[str, Any]] = tacc(self.fn, "locals")
        extra_locals: list[Dict[str, Any]] = []
        for loc in fn_locals:
            # A None-typed local is the singleton, no runtime value, so it
            # takes no slot: the direct path registers it with no alloca,
            # and the emitter's slot walk must not see one here.
            loc_type: Dict[str, Any] = tacc(loc, "type")
            loc_kind: str = tacc(loc_type, "kind")
            if loc_kind == "none":
                continue
            extra_locals.append(loc)
        for local in extra_locals:
            vid: int = builder.next_vid
            builder.next_vid = vid + 1
            lname: str = tacc(local, "name")
            tset(self.slot_vids, lname, vid)
            ltyp: Dict[str, Any] = tacc(local, "type")
            tset(self.local_types, lname, tacc(ltyp, "kind"))
        builder.start_block()
        # The prologue: every parameter stores into its slot value, the
        # direct path's `store i64 %a, ptr %tN` per parameter. Later reads
        # of the parameter's name read the slot, not the raw parameter.
        for param in params:
            pname: str = tacc(param, "name")
            self.store(pname, self.slots[pname])
        body: list[Dict[str, Any]] = tacc(self.fn, "body")
        self.emit_body(body)
        # A body that falls off the end returns None: the checker refuses a
        # non-None function that can (PS1004), so reaching here with an open
        # block means the function returns None and the direct path renders
        # `ret void` at the same point, at the end of the entry flow.
        if not builder.terminated:
            # A body that falls off the end returns None when the
            # function's return type is none; a non-None function that
            # can fall through is refused upstream (PS1004), so the only
            # non-void fall-off the lane sees is a try merge, which the
            # direct path renders `unreachable`.
            rt_kind: str = tacc(tacc(self.fn, "returnType"), "kind")
            if rt_kind == "none":
                builder.emit_ret_void()
            else:
                builder.emit_unreach()
        return builder.finish()

    def kind_of(self, name: str) -> str:
        params: list[Dict[str, Any]] = tacc(self.fn, "params")
        for param in params:
            pname: str = tacc(param, "name")
            if pname == name:
                ptyp: Dict[str, Any] = tacc(param, "type")
                pk: str = tacc(ptyp, "kind")
                return pk
        return self.local_types[name]

    def emit_body(self, body: list[Dict[str, Any]]) -> None:
        # A statement after the block died (both arms of a nested `if`
        # returned) is unreachable: the direct path drops it in
        # `emit_body`, so the lane drops it here too.
        builder: MirBuilder = self.builder
        for stmt in body:
            if builder.terminated:
                return
            self.emit_stmt(stmt)

    def emit_stmt(self, stmt: Dict[str, Any]) -> None:
        kind: str = tacc(stmt, "kind")
        if kind == "pass":
            return
        if kind == "assign":
            target: str = tacc(stmt, "target")
            value_expr: Dict[str, Any] = tacc(stmt, "value")
            if self.is_none(value_expr):
                # A None-typed value binds nothing: the None singleton has
                # no runtime value, so there is no slot write. A void call
                # still emits (its effects are the call itself), the way
                # the direct path emits the call then skips the store.
                vnode: str = tacc(value_expr, "kind")
                if vnode == "call":
                    self.emit_call_expr(value_expr)
                return
            value = self.emit_expr(value_expr)
            self.store(target, value)
            return
        if kind == "setitem":
            # The direct path evaluates container, index, then value, then
            # stashes the value cell and calls `ps_seq_set`; the MIR keeps
            # the same order and parks the stored value in `arg3`. A dict
            # store rides `MIR_MAP_PUT` the same way (`ps_map_put`).
            container = self.emit_expr(tacc(stmt, "container"))
            index = self.emit_expr(tacc(stmt, "index"))
            item = self.emit_expr(tacc(stmt, "value"))
            if _type_kind(tacc(tacc(stmt, "container"), "type")) == "dict":
                op_index: int = self.builder.emit(MIR_MAP_PUT, -1, container, index, item)
                container_type: Dict[str, Any] = tacc(tacc(stmt, "container"), "type")
                _mark_tuple_key(self.builder.fn, op_index, tacc(container_type, "key"))
                return
            self.builder.emit(MIR_SEQSET, -1, container, index, item)
            return
        if kind == "setattr":
            self.emit_setattr(stmt)
            return
        if kind == "expr":
            expr: Dict[str, Any] = tacc(stmt, "expr")
            if self.is_none(expr):
                # The direct path skips a None const expression statement;
                # a void call emits.
                enode: str = tacc(expr, "kind")
                if enode == "call":
                    self.emit_call_expr(expr)
                return
            self.emit_expr(expr)
            return
        if kind == "return":
            # A None-typed return lowers to the void `MIR_RET`: no value
            # rides it, the way the direct path renders `ret void` at the
            # same point in the flow. A void call as the returned value
            # emits first, then the void ret.
            rvalue: Dict[str, Any] = tacc(stmt, "value")
            if self.is_none(rvalue):
                rnode: str = tacc(rvalue, "kind")
                if rnode == "call":
                    self.emit_call_expr(rvalue)
                self.builder.emit_ret_void()
                return
            value = self.emit_expr(rvalue)
            self.builder.emit_ret(value)
            return
        if kind == "if":
            self.emit_if(stmt)
            return
        if kind == "while":
            self.emit_while(stmt)
            return
        if kind == "raise":
            # `range`'s zero-step check, iterator exhaustion and the
            # optional-cell guards: a bare `ps_raise_code` for
            # ValueError/AssertionError/StopIteration, and `ps_raise_msg`
            # for AttributeError's str const message, the direct path's
            # `emit_raise` arms.
            exc_name: str = tacc(stmt, "exc")
            exc_code: int = _MIR_EXC[exc_name]
            code = self.builder.const_w(exc_code)
            raw_message: Dict[str, Any] | None = None
            if thas(stmt, "message"):
                raw_message = tacc(stmt, "message")
            if raw_message is None:
                self.builder.emit_raise(code)
            else:
                message = self.emit_expr(raw_message)
                self.builder.emit_raisemsg(code, message)
            return
        if kind == "try":
            self.emit_try(stmt)
            return
        raise MirLowerError(f"the MIR leaf slice cannot lower statement {kind}")

    def emit_if(self, stmt: Dict[str, Any]) -> None:
        """One-level if without block arguments on the join.

        The join block takes the merge of the two arms' effects through
        ordinary stores to the shared slots; no value flows through a
        block argument in this slice, so the branch binds nothing.

        The three labels are reserved before the arms lower, matching
        the direct emitter's `fresh()` order (then, else, merge). The
        block ids do not: a nested `if` inside an arm opens blocks of
        its own, so the arms' forward jumps and the header's false edge
        are rewritten once the real ids are final.
        """
        builder = self.builder
        cond = self.emit_expr(tacc(stmt, "cond"))
        then_lid = self.reserve_label()
        else_lid = self.reserve_label()
        merge_lid = self.reserve_label()
        then_id = len(builder.fn.blocks)
        builder.emit_br(cond, then_id, -1, [], [])
        self._record_terminator()
        builder.start_block(hint="then", label_id=then_lid)
        then_body: list[Dict[str, Any]] = tacc(stmt, "then")
        self.emit_body(then_body)
        then_dead = builder.terminated
        # The arm's jump to the join lives in the arm's last block: a
        # nested `if` inside the arm leaves its own join block open, and
        # the direct path continues the arm there.
        then_last: int = builder.current_bid()
        if not then_dead:
            builder.emit_jmp(-1)
            self._record_terminator()
        else_id = len(builder.fn.blocks)
        self.patch_br_false(then_id - 1, else_id)
        builder.start_block(hint="else", label_id=else_lid)
        else_body: list[Dict[str, Any]] = tacc(stmt, "else")
        self.emit_body(else_body)
        else_dead = builder.terminated
        else_last: int = builder.current_bid()
        if not else_dead:
            builder.emit_jmp(-1)
            self._record_terminator()
        if then_dead and else_dead:
            return
        merge_id = len(builder.fn.blocks)
        if not then_dead:
            self.patch_jmp(then_last, merge_id)
        if not else_dead:
            self.patch_jmp(else_last, merge_id)
        builder.start_block(hint="merge", label_id=merge_lid)
        orelse: list[Dict[str, Any]] = []
        if thas(stmt, "orelse"):
            orelse = tacc(stmt, "orelse")
        self.emit_body(orelse)

    def emit_while(self, stmt: Dict[str, Any]) -> None:
        """A plain `while`: header block, body block, exit block.

        The label order mirrors `_stmts.emit_while`'s `fresh` sequence
        (`while.cond`, `while.body`, `while.end`), so the emitter's
        labels land on the direct path's. The body's effects merge
        through the shared slots the same way the `if` arms' do: no
        value flows through a block argument in this slice.

        The exit's block id is not final until the body lowers: a nested
        `if` inside the body opens blocks of its own, so the header's
        false edge is rewritten once the exit's id is final.
        """
        builder = self.builder
        cond_lid = self.reserve_label()
        body_lid = self.reserve_label()
        end_lid = self.reserve_label()
        cond_id = len(builder.fn.blocks)
        body_id = cond_id + 1
        builder.emit_jmp(cond_id)
        self._record_terminator()
        builder.start_block(hint="while.cond", label_id=cond_lid)
        cond = self.emit_expr(tacc(stmt, "cond"))
        builder.emit_br(cond, body_id, -1, [], [])
        self._record_terminator()
        builder.start_block(hint="while.body", label_id=body_lid)
        body: list[Dict[str, Any]] = tacc(stmt, "body")
        self.emit_body(body)
        if not builder.terminated:
            builder.emit_jmp(cond_id)
        self.patch_br_false(cond_id, len(builder.fn.blocks))
        builder.start_block(hint="while.end", label_id=end_lid)

    def emit_try(self, stmt: Dict[str, Any]) -> None:
        """A `try` statement: the callsite half of the direct path's
        `emit_try`. The body (and, for a finally desugar, the inner
        try's handlers) rides the direct-emitted `ps.try.N` outline the
        splice leaves in place; this walk emits only what the caller
        emits: the env pack, the `ps_try_call`, the flow and exception
        probes, and the handler or `fin.*` dispatch.

        Label reservation mirrors `_stmts.emit_try`'s `fresh()` order so
        the emitted `L<n>.<hint>` labels land on the direct path's, and
        `next_outline` names the same `ps.try.N` `_emit_outline` minted.
        """
        finalbody: list[Dict[str, Any]] = _mir_items(stmt, "finalbody")
        if finalbody:
            self._emit_try_finally(stmt, finalbody)
            return
        self._emit_try_plain(stmt)

    def _outline_name(self, stmt: Dict[str, Any], advance: int | None = None) -> str:
        """The `ps.try.N` symbol this try's outline carries, and the
        counter advance its whole emission costs.

        `advance` overrides the cost when the callsite itself walks part
        of the try later: the finally desugar emits `finalbody` at three
        outcome sites, and those walks mint the nested trys' outlines as
        they go. Advancing the whole cost upfront would skip exactly the
        numbers the outcome-site references then name - the desugar's
        `use of undefined value` for any try inside a finally body.
        """
        name: str = "ps.try." + str(self.next_outline)
        import os as _os

        if tget(_os.environ, "PYSC_OUTLINE_DEBUG"):
            print(
                f"[outline] mint {name} advance={advance}"
                f" cost={_mir_try_cost(stmt) if advance is None else 'n/a'} fn={getattr(self, 'fn', {})}"
            )
        self.next_outline = self.next_outline + (advance if advance is not None else _mir_try_cost(stmt))
        return name

    def _try_env_names(self, body: list[Dict[str, Any]]) -> list[str]:
        """The env slot names, in the direct path's order: the sorted
        intersection of the body's used names with the stored slots."""
        used: Dict[str, int] = _mir_used_names(body)
        touched: list[str] = []
        for name in sorted(used):
            if name in self.slot_vids:
                touched.append(name)
        return touched

    def _try_pack(self, names: list[str], written: list[str] | None = None, owned: list[str] | None = None) -> int:
        vid: int = self.builder.emit_val(MIR_TRYPACK, -1, -1, MIR_P)
        entry = "trypack " + " ".join(names)
        if written:
            # The write-captures trail the env names behind the `;w`
            # separator: the outline's stores through the env pointers
            # are bare memory writes the parent's ownership counting
            # cannot see, so a slot the body writes must stay out of the
            # teardown discipline unless the copy-out transfer owns it.
            # A slot it only reads is a borrowed alias the counting
            # tolerates - the read-only capture is what lets try-region
            # containers count at all.
            entry += " ;w " + " ".join(written)
        if owned:
            # `;ow` is the subset of writes whose values are provably
            # fresh constructions and whose objects the outline never
            # reads. Emission copies those slots through shadow storage
            # and adopts the final construction reference after the call.
            entry += " ;ow " + " ".join(owned)
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = entry
        return vid

    def _try_call(self, env: int, outline: str) -> int:
        vid: int = self.builder.emit_val(MIR_TRYCALL, env, -1, MIR_W)
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = "trycall " + outline
        return vid

    def _emit_handler_match(self, ecode: int, handler: Dict[str, Any]) -> int:
        """One `ps_exc_isa` check plus the `!= 0` flag, the admitted
        `_exc_match` shape (`_supported_try_handler` guaranteed it)."""
        builder: MirBuilder = self.builder
        names: list[str] = _mir_items(handler, "exc")
        wanted: int = 0
        for name in names:
            if name in _MIR_EXC:
                wanted = _MIR_EXC[name]
        call: int = builder.emit_val(MIR_EXCISA, ecode, builder.const_w(wanted), MIR_W)
        return builder.emit_val(MIR_TRYNE, call, -1, MIR_B)

    def _emit_try_ret(self) -> None:
        """The propagated return/suspend tail: both spell the same two
        lines at the top level (`_emit_propagated_return` and
        `_emit_propagated_suspend` coincide outside an outline)."""
        builder: MirBuilder = self.builder
        rt_kind: str = tacc(tacc(self.fn, "returnType"), "kind")
        if rt_kind == "none":
            builder.emit_ret_void()
            return
        tag: int = _fn_result_tag(self.fn)
        value: int = builder.emit_val(MIR_RETLOD, -1, tag, tag)
        builder.emit_ret(value)

    def _emit_try_plain(self, stmt: Dict[str, Any]) -> None:
        """`try`/`except` without `finally`: the `try.handler`/`try.cont`
        dispatch `_stmts.emit_try` emits for the plain shape."""
        builder: MirBuilder = self.builder
        outline: str = self._outline_name(stmt)
        body: list[Dict[str, Any]] = _mir_items(stmt, "body")
        env_names: list[str] = self._try_env_names(body)
        written_names: list[str] = sorted(name for name in _mir_written_names(body) if name in env_names)
        owned_names: list[str] = sorted(name for name in _mir_owned_write_names(body) if name in written_names)
        env: int = self._try_pack(env_names, written_names, owned_names)
        code: int = self._try_call(env, outline)
        # The outline writes the packed names' slots through the env
        # pointers, invisible to the MIR: their cached values are stale.
        for name in env_names:
            self.slot_vals.pop(name, None)
        raised: int = builder.emit_val(MIR_TRYNE, code, -1, MIR_B)
        hand_lid: int = self.reserve_label()
        cont_lid: int = self.reserve_label()
        hand_id: int = len(builder.fn.blocks)
        header_bid: int = builder.current_bid()
        builder.emit_br(raised, hand_id, -1, [], [])
        self._record_terminator()
        builder.start_block(hint="try.handler", label_id=hand_lid)
        merge_lid: int = self.reserve_label()
        ret_lid: int = self.reserve_label()
        ecode: int = builder.emit_val(MIR_EXCCODE, -1, -1, MIR_W)
        handlers: list[Dict[str, Any]] = _mir_items(stmt, "handlers")
        jmp_bids: list[int] = []
        for index in range(len(handlers)):
            handler: Dict[str, Any] = handlers[index]
            take_lid: int = self.reserve_label()
            miss_lid: int = self.reserve_label()
            cond: int = self._emit_handler_match(ecode, handler)
            take_id: int = len(builder.fn.blocks)
            br_bid: int = builder.current_bid()
            builder.emit_br(cond, take_id, -1, [], [])
            self._record_terminator()
            builder.start_block(hint="try.h" + str(index), label_id=take_lid)
            self.emit_body(_mir_items(handler, "body"))
            if not builder.terminated:
                # The exception spike, stage 1: the record dies with the
                # handler. Every admitted handler is the safe shape -
                # `_supported_try_handler` refuses the excslot binding, so
                # nothing can carry the record past this point, and a
                # handler that re-raises terminates the block (the release
                # simply never emits). The clear rides the runtime helper:
                # a nested exception caught inside the body already ended
                # its own record, so the threadlocal no longer names this
                # one and the release no-ops - the leak direction, never
                # corruption.
                release_vid: int = builder.add_callee("rt:ps_exc_release_current")
                builder.emit_call(release_vid, [], MIR_VOID)
                builder.emit_jmp(-1)
                self._record_terminator()
                jmp_bids.append(builder.current_bid())
            miss_id: int = len(builder.fn.blocks)
            self.patch_br_false(br_bid, miss_id)
            builder.start_block(hint="try.miss", label_id=miss_lid)
        # Every handler missed: the direct path reraises the in-flight
        # exception and ends the block.
        builder.emit_reraise()
        cont_id: int = len(builder.fn.blocks)
        self.patch_br_false(header_bid, cont_id)
        # The merge and the propagated-return block sit five blocks past
        # the continuation in the fixed outcome layout (cont, notret,
        # susp, fell, ret, merge), none of which opens a nested block.
        merge_id: int = cont_id + 5
        for jmp_bid in jmp_bids:
            self.patch_jmp(jmp_bid, merge_id)
        builder.start_block(hint="try.cont", label_id=cont_lid)
        flow: int = builder.emit_val(MIR_FLOWLD, -1, -1, MIR_W)
        leave: int = builder.emit_val(MIR_TRYICMP, flow, builder.const_w(1), MIR_B)
        susp: int = builder.emit_val(MIR_TRYICMP, flow, builder.const_w(2), MIR_B)
        susp_lid: int = self.reserve_label()
        notret_lid: int = self.reserve_label()
        fell_lid: int = self.reserve_label()
        notret_id: int = cont_id + 1
        susp_id: int = cont_id + 2
        fell_id: int = cont_id + 3
        ret_id: int = cont_id + 4
        builder.emit_br(leave, ret_id, notret_id, [], [])
        self._record_terminator()
        builder.start_block(hint="try.notret", label_id=notret_lid)
        builder.emit_br(susp, susp_id, fell_id, [], [])
        self._record_terminator()
        builder.start_block(hint="try.susp", label_id=susp_lid)
        self._emit_try_ret()
        builder.start_block(hint="try.fell", label_id=fell_lid)
        builder.emit_jmp(merge_id)
        self._record_terminator()
        builder.start_block(hint="try.ret", label_id=ret_lid)
        self._emit_try_ret()
        builder.start_block(hint="try.merge", label_id=merge_lid)

    def _emit_try_finally(self, stmt: Dict[str, Any], finalbody: list[Dict[str, Any]]) -> None:
        """`try`/`finally` (the E2 desugar): body+handlers+orelse ride an
        inner try inside one outline; the callsite runs `finalbody` at
        the raise, return and continue outcome sites."""
        builder: MirBuilder = self.builder
        # The upfront advance covers only what the direct emitter mints
        # before the callsite continues: the outer outline, the inner
        # try's own outline inside it, and the nested trys of body,
        # handlers and orelse riding along. The finalbody nested trys are
        # minted by the outcome-site walks below, three times over, exactly
        # as the direct emitter mints them at its three outcome sites.
        outline: str = self._outline_name(stmt, advance=2 + _mir_inner_cost(stmt))
        inner: Dict[str, Any] = {
            "kind": "try",
            "body": _mir_items(stmt, "body"),
            "handlers": _mir_items(stmt, "handlers"),
            "span": tacc(stmt, "span") if thas(stmt, "span") else {},
        }
        orelse: list[Dict[str, Any]] = _mir_items(stmt, "orelse")
        if orelse:
            tset(inner, "orelse", orelse)
        for flag in ("brk", "cont"):
            if thas(stmt, flag) and tacc(stmt, flag) is not None:
                tset(inner, flag, tacc(stmt, flag))
        env_names: list[str] = self._try_env_names([inner])
        written_names: list[str] = sorted(name for name in _mir_written_names([inner]) if name in env_names)
        owned_names: list[str] = sorted(name for name in _mir_owned_write_names([inner]) if name in written_names)
        env: int = self._try_pack(env_names, written_names, owned_names)
        code: int = self._try_call(env, outline)
        # The outline writes the packed names' slots through the env
        # pointers, invisible to the MIR: their cached values are stale.
        for name in env_names:
            self.slot_vals.pop(name, None)
        raised: int = builder.emit_val(MIR_TRYNE, code, -1, MIR_B)
        raise_lid: int = self.reserve_label()
        norm_lid: int = self.reserve_label()
        merge_lid: int = self.reserve_label()
        ret_lid: int = self.reserve_label()
        raise_id: int = len(builder.fn.blocks)
        header_bid: int = builder.current_bid()
        builder.emit_br(raised, raise_id, -1, [], [])
        self._record_terminator()
        builder.start_block(hint="fin.raise", label_id=raise_lid)
        saved: int = builder.emit_val(MIR_EXCCUR, -1, -1, MIR_P)
        self.emit_body(finalbody)
        if not builder.terminated:
            builder.emit_raiseexc(saved)
        norm_id: int = len(builder.fn.blocks)
        self.patch_br_false(header_bid, norm_id)
        builder.start_block(hint="fin.norm", label_id=norm_lid)
        flow: int = builder.emit_val(MIR_FLOWLD, -1, -1, MIR_W)
        leave: int = builder.emit_val(MIR_TRYICMP, flow, builder.const_w(1), MIR_B)
        susp: int = builder.emit_val(MIR_TRYICMP, flow, builder.const_w(2), MIR_B)
        cont_lid: int = self.reserve_label()
        susp_lid: int = self.reserve_label()
        notret_lid: int = self.reserve_label()
        norm_br_bid: int = builder.current_bid()
        builder.emit_br(leave, -1, -1, [], [])
        self._record_terminator()
        notret_bid: int = builder.start_block(hint="fin.notret", label_id=notret_lid)
        builder.emit_br(susp, -1, -1, [], [])
        self._record_terminator()
        ret_bid: int = builder.start_block(hint="fin.ret", label_id=ret_lid)
        self.emit_body(finalbody)
        if not builder.terminated:
            self._emit_try_ret()
        susp_bid: int = builder.start_block(hint="fin.susp", label_id=susp_lid)
        self._emit_try_ret()
        cont_bid: int = builder.start_block(hint="fin.cont", label_id=cont_lid)
        self.emit_body(finalbody)
        cont_jmp_bid: int = -1
        if not builder.terminated:
            builder.emit_jmp(-1)
            self._record_terminator()
            cont_jmp_bid = builder.current_bid()
        merge_bid: int = len(builder.fn.blocks)
        # The forward edges land once every outcome block's id is final:
        # `leave` picks the propagated return, `susp` picks the propagated
        # suspend, and the continue arm jumps the merge.
        self.patch_br_true(norm_br_bid, ret_bid)
        self.patch_br_false(norm_br_bid, notret_bid)
        self.patch_br_true(notret_bid, susp_bid)
        self.patch_br_false(notret_bid, cont_bid)
        if cont_jmp_bid >= 0:
            self.patch_jmp(cont_jmp_bid, merge_bid)
        builder.start_block(hint="fin.merge", label_id=merge_lid)

    def store(self, name: str, value: int) -> None:
        """A store to `name`: a `MIR_COPY` into the name's slot value.

        The slot value is a MIR value id (never the parameter's own id), so
        the emitter renders every definition of a name as one `store` into
        the name's alloca; reads that cannot reuse a live SSA value render
        as `load`s from it. `arg2` of the copy carries the value's tag
        (`copy_result_type` reads it), so the verifier's type walk stays
        true. The store also records the value as the name's live SSA
        value for the rest of the block: reads in this block can use it
        directly.
        """
        vid = self.slot_vids.get(name)
        if vid is None:
            raise MirLowerError(f"the MIR leaf slice has no slot for {name}")
        tag = _param_tag(self.kind_of(name))
        self.builder.emit(MIR_COPY, vid, value, tag)
        tset(self.slot_vals, name, (self.builder.current_bid(), value))

    def load_slot(self, name: str) -> int:
        """The operand for a read of `name`: the live value when known.

        MIR is SSA: when the name's current value was produced earlier in
        this same block (a store, or an earlier read's slot copy), the
        read reuses that value id directly and emits nothing. The slot
        alloca still receives every store, so a read that crosses a block
        boundary — a join, a loop header, a try arm — or the first read
        of a block emits the `MIR_COPY` from the slot that renders as the
        `load`, keeping the alloca authoritative across control flow.
        """
        vid = self.slot_vids.get(name)
        if vid is None:
            raise MirLowerError(f"the MIR leaf slice has no slot for {name}")
        tag = _param_tag(self.kind_of(name))
        cached = self.slot_vals.get(name)
        if tag != MIR_S and cached is not None and cached[0] == self.builder.current_bid():
            return cached[1]
        # A str/bytes read always copies out of the cell: the copy is the
        # read's ownership acquisition. Reusing the producer's SSA value
        # would pass the cell-owned reference to a consumer with no incref,
        # so the consumption release would drop the binding itself.
        copied = self.builder.emit_copy(vid, tag)
        tset(self.slot_vals, name, (self.builder.current_bid(), copied))
        return copied

    def emit_expr(self, expr: Dict[str, Any]) -> int:
        kind: str = tacc(expr, "kind")
        if kind == "const":
            return self.emit_const(expr)
        if kind == "name":
            return self.load_slot(tacc(expr, "id"))
        if kind == "binary":
            return self.emit_binary(expr)
        if kind == "compare":
            return self.emit_compare(expr)
        if kind == "contains":
            return self.emit_contains(expr)
        if kind == "unary":
            return self.emit_unary(expr)
        if kind == "call":
            return self.emit_call_expr(expr)
        if kind == "cast":
            return self.emit_cast(expr)
        if kind == "list":
            return self.emit_list(expr)
        if kind == "dict":
            return self.emit_dict(expr)
        if kind == "subscript":
            return self.emit_subscript(expr)
        if kind == "attr":
            return self.emit_attr(expr)
        raise MirLowerError(f"the MIR leaf slice cannot lower expression {kind}")

    def emit_call_expr(self, expr: Dict[str, Any]) -> int:
        """A call to an admitted same-module function: a `MIR_CALL`.

        The callee rides `arg1` as the callee entry value id (allocated
        through `MirBuilder.add_callee`, named in the function's callee
        table); arguments evaluate left to right, then the call; the
        result tag is the callee's return kind (`MIR_VOID` for a None
        return). A void call returns -1: the direct path binds nothing.
        """
        callee: Dict[str, Any] = tacc(expr, "callee")
        ckind: str = tacc(callee, "kind")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        if ckind == "class":
            class_name: str = tacc(callee, "name")
            if class_name.startswith("tuple_") and len(args) == 0:
                return self.emit_newobj(expr)
            return self.emit_initcall(expr)
        if ckind == "builtin":
            cname: str = tacc(callee, "name")
            if cname == "len" and len(args) == 1:
                arg0: Dict[str, Any] = args[0]
                arg0_type: Dict[str, Any] = tacc(arg0, "type")
                if _is_supported_list(arg0_type):
                    seq = self.emit_expr(arg0)
                    return self.builder.emit_val(MIR_SEQLEN, seq, -1, MIR_W)
                if _type_kind(arg0_type) == "bytearray":
                    # Same header shape as every sequence: the length
                    # field rides where ps_seq_len reads it.
                    seq = self.emit_expr(arg0)
                    return self.builder.emit_val(MIR_SEQLEN, seq, -1, MIR_W)
                if _type_kind(arg0_type) == "dict":
                    # `len(d)` reads `ps_map_len`, the direct builtin arm.
                    mapping = self.emit_expr(arg0)
                    return self.builder.emit_val(MIR_MAP_LEN, mapping, -1, MIR_W)
        if ckind == "method":
            return self.emit_method_call(expr)
        if ckind == "module":
            cmodule: str = tacc(callee, "module")
            mname: str = tacc(callee, "name")
            if cmodule == "builtins" and mname == "list.append":
                symbol: str = tacc(expr, "symbol")
                if symbol == "ps_list_push":
                    seq = self.emit_expr(args[0])
                    item = self.emit_expr(args[1])
                    self.builder.emit(MIR_SEQPUSH, -1, seq, item)
                    return -1
            if cmodule == "builtins" and mname == "format":
                return self.emit_format_call(expr)
            if cmodule == "builtins" and mname in _CONTAINER_REPR_CALLS:
                return self.emit_container_repr(expr)
            rt_symbol: str = _rt_call_symbol(cmodule, mname, expr)
            if rt_symbol != "":
                # A runtime-ABI call: the `rt:` callee prefix marks the
                # name table entry so the emitter renders the `ps_*`
                # symbol directly instead of resolving a module function.
                rargs: list[int] = []
                for arg in args:
                    rargs.append(self.emit_expr(arg))
                rtype: Dict[str, Any] = tacc(expr, "type")
                rkind: str = tacc(rtype, "kind")
                rtag: int = MIR_VOID
                if rkind != "none":
                    rtag = _param_tag(rkind)
                rt_vid: int = self.builder.add_callee("rt:" + rt_symbol)
                dst: int = self.builder.emit_call(rt_vid, rargs, rtag)
                if rt_symbol in {"ps_map_del", "ps_map_del_owning"} and len(args) == 2:
                    del_type: Dict[str, Any] = tacc(tacc(args[0], "type"), "key")
                    _mark_tuple_key(self.builder.fn, len(self.builder.fn.ops) - 1, del_type)
                if rt_symbol == "ps_dict_items":
                    # The emission needs the element tuple class's layout:
                    # the byte offsets are compile-time constants of the
                    # class type, which the mir does not carry - the
                    # direct lane reads them off the LLVM type with
                    # null-GEPs, and the marker carries the class name so
                    # the mir emission renders the same recipe.
                    elem: Dict[str, Any] = tacc(tacc(expr, "type"), "elem")
                    self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = "items " + tacc(elem, "name")
                return dst
        name: str = tacc(callee, "name")
        ckind: str = tacc(callee, "kind")
        if ckind == "builtin" and name == "print":
            return self.emit_print(expr)
        if ckind == "builtin" and name in _BUILTIN_CALLS:
            return self.emit_builtin_call(expr)
        if ckind == "module" and cmodule == "builtins" and name in _MODULE_CALLS:
            return self.emit_module_call(expr)
        target: Dict[str, Any] | None = self.callees.get(name)
        if target is None:
            module_fns = self.module_fns
            if module_fns is None:
                raise MirLowerError(f"the MIR leaf slice has no lowered callee {name}")
            if name in module_fns:
                raise MirLowerError(f"the MIR leaf slice has no lowered callee {name}")
        # A `target` of None here is the admitted non-module callee: a
        # call to a name no function of this module defines (a fenced
        # sibling the IR still references). The module-level walk
        # admitted it because there is no callee record to check; the
        # MIR records the call and a fenced module never reaches
        # emission, so the result tag comes from the expression's own
        # type instead of the callee record.
        callee_vid: int = self.builder.add_callee(name)
        values: list[int] = []
        for arg in args:
            values.append(self.emit_expr(arg))
        typ: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(typ, "kind")
        if tkind == "none":
            self.builder.emit_call(callee_vid, values, MIR_VOID)
            return -1
        tag: int = _param_tag(tkind)
        if target is not None:
            tag = _fn_result_tag(target)
        return self.builder.emit_call(callee_vid, values, tag)

    def emit_list(self, expr: Dict[str, Any]) -> int:
        """A list literal: evaluate the elements, `MIR_NEWSEQ`, then one
        `MIR_SEQSET` per element, the direct path's order."""
        elems: list[Dict[str, Any]] = tacc(expr, "elems")
        values: list[int] = []
        for elem in elems:
            values.append(self.emit_expr(elem))
        list_type: Dict[str, Any] = tacc(expr, "type")
        elem_type: Dict[str, Any] = tacc(list_type, "elem")
        ekind: str = tacc(elem_type, "kind")
        # The stride mirrors the direct emitter's `_elem_size`: pointer
        # elements (nested lists) are 8 bytes like the scalars, str cells
        # are the 16-byte `%ps.buf` prefix, bool is one byte.
        elem_size: int = 8
        if ekind == "bool":
            elem_size = 1
        elif ekind == "str" or ekind == "bytes" or ekind == "any":
            elem_size = 16
        # The teardown tag (stage 3 of #2337): what one cell carries, so the
        # release walk knows whether members need releasing. Buf cells are
        # the str/bytes shape; object cells release recursively; everything
        # else is the no-walk zero — the leak-safe default, since a missing
        # tag leaks members rather than releasing memory it misreads.
        cell_kind = 0
        if ekind == "str" or ekind == "bytes":
            cell_kind = 1
        elif ekind == "list" or ekind == "dict" or ekind == "set":
            cell_kind = 2
        # tuple elements stay kind 0: tuple values are tuple-key records
        # whose first word is the field count, not an rc word, so the
        # object walk must never touch them (the leak-safe default).
        seq: int = self.builder.emit_val3(
            MIR_NEWSEQ,
            self.builder.const_w(elem_size),
            self.builder.const_w(len(values)),
            self.builder.const_w(cell_kind),
            MIR_P,
        )
        for index in range(len(values)):
            self.builder.emit(MIR_SEQSET, -1, seq, self.builder.const_w(index), values[index])
        return seq

    def emit_newobj(self, expr: Dict[str, Any]) -> int:
        """A `tuple_N_*` constructor call: `MIR_NEWOBJ` with the class
        name interned as a `MIR_S` constant the emitter reads without
        materializing. The slice admits only the no-argument form (the
        IR writes fields through `setattr` after the bare alloc)."""
        callee: Dict[str, Any] = tacc(expr, "callee")
        name: str = tacc(callee, "name")
        return self.builder.emit_val(MIR_NEWOBJ, self.builder.const_s(name), -1, MIR_P)

    def emit_initcall(self, expr: Dict[str, Any]) -> int:
        """A user-class constructor call: `MIR_INITCALL`.

        The class name interns as a `MIR_S` constant the emitter reads
        without materializing (the `MIR_NEWOBJ` convention); the
        constructor arguments evaluate left to right and ride
        `call_args`, the `MIR_CALL` channel. The emitter allocates the
        `%cls.<name>` struct and runs `cls.<name>.__init__` when the
        class defines one, the direct `emit_constructor`'s shape.
        """
        callee: Dict[str, Any] = tacc(expr, "callee")
        name: str = tacc(callee, "name")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        values: list[int] = []
        for arg in args:
            values.append(self.emit_expr(arg))
        vid: int = self.builder.emit_val(MIR_INITCALL, self.builder.const_s(name), -1, MIR_P)
        self.builder.fn.call_args[len(self.builder.fn.ops) - 1] = values
        return vid

    def emit_setattr(self, stmt: Dict[str, Any]) -> None:
        """A field write: object then value (the direct order), then
        `MIR_SETATTR` keyed by a `<class>.<field>` `MIR_S` constant."""
        obj = self.emit_expr(tacc(stmt, "object"))
        value = self.emit_expr(tacc(stmt, "value"))
        object_node: Dict[str, Any] = tacc(stmt, "object")
        otyp: Dict[str, Any] = tacc(object_node, "type")
        cls_name: str = tacc(otyp, "name")
        field: str = tacc(stmt, "name")
        key: int = self.builder.const_s(cls_name + "." + field)
        self.builder.emit(MIR_SETATTR, -1, obj, value, key)

    def emit_attr(self, expr: Dict[str, Any]) -> int:
        """A field read: `MIR_GETATTR` keyed the same way, the field's
        type tag riding `arg3` (the `MIR_SEQGET` convention)."""
        obj = self.emit_expr(tacc(expr, "value"))
        value_node: Dict[str, Any] = tacc(expr, "value")
        vtyp: Dict[str, Any] = tacc(value_node, "type")
        cls_name: str = tacc(vtyp, "name")
        field: str = tacc(expr, "name")
        key: int = self.builder.const_s(cls_name + "." + field)
        rkind: str = _type_kind(tacc(expr, "type"))
        tag: int = _param_tag(rkind)
        return self.builder.emit_val3(MIR_GETATTR, obj, key, tag, tag)

    def emit_dict(self, expr: Dict[str, Any]) -> int:
        """A dict literal: evaluate pairs, `ps_map_new`, then `MIR_MAP_PUT`s."""
        pairs: list[Dict[str, Any]] = tacc(expr, "pairs")
        keys: list[int] = []
        vals: list[int] = []
        for pair in pairs:
            key_node: Dict[str, Any] = tacc(pair, "key")
            val_node: Dict[str, Any] = tacc(pair, "value")
            key = self.emit_expr(key_node)
            val = self.emit_expr(val_node)
            if _is_str_const(key_node):
                key = self.builder.emit_copy(key, MIR_S)
            if _is_str_const(val_node):
                val = self.builder.emit_copy(val, MIR_S)
            keys.append(key)
            vals.append(val)
        typ: Dict[str, Any] = tacc(expr, "type")
        key_t: Dict[str, Any] = tacc(typ, "key")
        val_t: Dict[str, Any] = tacc(typ, "value")
        key_kind: int = _map_key_kind(key_t)
        val_kind: int = 0
        vkind: str = _type_kind(val_t)
        if vkind == "str" or vkind == "bytes":
            val_kind = 1
        elif vkind == "list" or vkind == "dict" or vkind == "set":
            # tuple values stay kind 0: their records carry no rc word,
            # and the teardown walk must never touch them.
            val_kind = 2
        reg: int = self._map_new(key_kind, _elem_size(key_t), _elem_size(val_t), len(keys), val_kind)
        for index in range(len(keys)):
            op_index: int = self.builder.emit(MIR_MAP_PUT, -1, reg, keys[index], vals[index])
            _mark_tuple_key(self.builder.fn, op_index, key_t)
        return reg

    def _map_new(self, key_kind: int, key_size: int, val_size: int, count: int, val_kind: int = 0) -> int:
        callee = self.builder.add_callee("rt:ps_map_new_k")
        args = [
            self.builder.const_w(key_kind),
            self.builder.const_w(key_size),
            self.builder.const_w(val_size),
            self.builder.const_w(count),
            self.builder.const_w(val_kind),
        ]
        return self.builder.emit_call(callee, args, MIR_P)

    def emit_subscript(self, expr: Dict[str, Any]) -> int:
        """A subscript load: container then index.

        A list load is `MIR_SEQGET` with the element tag in `arg3` (the
        direct path's `ps_seq_get` + cell reload); a dict load is
        `MIR_MAP_GET` the same way (`ps_map_get`). A str load is the
        direct path's `ps_str_get` buffer-out call, carried as a marked
        `MIR_CALL` (`strget`) since its argument order — buffer parts of
        the string, then the index — is the abi walk's, not the seq
        op's.
        """
        value_node: Dict[str, Any] = tacc(expr, "value")
        vkind: str = _type_kind(tacc(value_node, "type"))
        if vkind == "str":
            seq = self.emit_expr(value_node)
            index = self.emit_expr(tacc(expr, "index"))
            callee_vid: int = self.builder.add_callee("strget")
            dst: int = self.builder.emit_call(callee_vid, [seq, index], MIR_S)
            self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = "strget"
            return dst
        if vkind == "bytearray":
            # ps_ba_get answers the widened byte directly (issue #2477) -
            # the generic seqget machinery cannot serve the elem-1 shape,
            # its fixed-width cell reload would read bytes past the cell.
            seq = self.emit_expr(value_node)
            index = self.emit_expr(tacc(expr, "index"))
            callee_vid = self.builder.add_callee("rt:ps_ba_get")
            return self.builder.emit_call(callee_vid, [seq, index], MIR_W)
        value = self.emit_expr(value_node)
        index = self.emit_expr(tacc(expr, "index"))
        result_type: Dict[str, Any] = tacc(expr, "type")
        rkind: str = tacc(result_type, "kind")
        tag: int = _param_tag(rkind)
        if _type_kind(tacc(tacc(expr, "value"), "type")) == "dict":
            dst: int = self.builder.emit_val3(MIR_MAP_GET, value, index, tag, tag)
            value_type: Dict[str, Any] = tacc(tacc(expr, "value"), "type")
            _mark_tuple_key(self.builder.fn, len(self.builder.fn.ops) - 1, tacc(value_type, "key"))
            return dst
        return self.builder.emit_val3(MIR_SEQGET, value, index, tag, tag)

    def emit_print(self, expr: Dict[str, Any]) -> int:
        """A `print` call: the args lower, then one void `MIR_CALL`.

        The callee is the builtin's name (`print`) in the function's
        callee table: the same table a user callee rides, and the
        emitter resolves the name to the builtin's emission there. The
        arguments evaluate left to right (the direct path's order); the
        call produces nothing (`MIR_VOID`), so the lowerer binds no
        value. The direct path emits the argument expressions in
        `_emit_call`'s first loop, before the dispatch the `print` arm
        reads, so the order matches.
        """
        args: list[Dict[str, Any]] = tacc(expr, "args")
        values: list[int] = []
        for arg in args:
            values.append(self.emit_expr(arg))
        callee_vid: int = self.builder.add_callee("print")
        self.builder.emit_call(callee_vid, values, MIR_VOID)
        # The builtin marks its call out of band: a user function named
        # `print` shares the callee-table name, so the emitter reads the
        # marker to tell the builtin form from the user call.
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = "print"
        return -1

    def emit_builtin_call(self, expr: Dict[str, Any]) -> int:
        """An admitted builtin call (`len`/`str`/`int`): a marked `MIR_CALL`.

        The callee-table name is the builtin's, the same out-of-band marker
        convention `print` uses: a user function named `len` shares the
        table, so the emitter reads `helpers` to pick the builtin arm.
        `str` of a str argument is the identity — the direct path returns
        the value unchanged — so the lowerer binds the argument itself
        and emits nothing.
        """
        callee: Dict[str, Any] = tacc(expr, "callee")
        name: str = tacc(callee, "name")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        arg: Dict[str, Any] = args[0]
        atyp: Dict[str, Any] = tacc(arg, "type")
        akind: str = tacc(atyp, "kind")
        value: int = self.emit_expr(arg)
        if name == "str" and akind == "str":
            return value
        etype: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(etype, "kind")
        tag: int = MIR_S if tkind == "str" else MIR_W
        callee_vid: int = self.builder.add_callee(name)
        dst: int = self.builder.emit_call(callee_vid, [value], tag)
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = f"builtin:{name}"
        return dst

    def emit_format_call(self, expr: Dict[str, Any]) -> int:
        """An admitted `builtins.format` call: a marked `MIR_CALL`.

        The arguments evaluate left to right (the format string first);
        the marker carries the `ps_str_format` style code since the MIR
        call record has no expr payload for `format_style`.
        """
        style: str = "percent"
        if thas(expr, "format_style"):
            style = _opt_str(expr, "format_style")
        style_code: int = 1 if style == "dot" else 0
        args: list[Dict[str, Any]] = tacc(expr, "args")
        values: list[int] = []
        for arg in args:
            values.append(self.emit_expr(arg))
        callee_vid: int = self.builder.add_callee("format")
        dst: int = self.builder.emit_call(callee_vid, values, MIR_S)
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = f"format:{style_code}"
        return dst

    def emit_method_call(self, expr: Dict[str, Any]) -> int:
        """An admitted method call (`str.join`, `str.split`, `str.rsplit`):
        a marked `MIR_CALL`.

        The arguments evaluate left to right; the callee name is the
        receiver-qualified spelling (`str.join`, `str.split`) and the
        `method:` helper marker tells the emitter apart from a user
        function of the same spelling, the same out-of-band convention
        `builtin:`/`abi ` use. `join` returns a str (`MIR_S`); the split
        family returns `list[str]` (`MIR_P`).
        """
        callee: Dict[str, Any] = tacc(expr, "callee")
        name: str = tacc(callee, "name")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        values: list[int] = []
        for arg in args:
            values.append(self.emit_expr(arg))
        callee_rkind: str = tacc(callee, "receiver") if thas(callee, "receiver") else ""
        if callee_rkind in ("int", "float"):
            callee_name = callee_rkind + "." + name
            tag = MIR_B if name == "is_integer" else MIR_W
        elif name == "join":
            callee_name = "str.join"
            tag = MIR_S
        elif name == "splitlines":
            callee_name = "str.splitlines"
            tag = MIR_P
        elif name == "startswith" or name == "endswith":
            callee_name = "str." + name
            tag = MIR_B
        elif name in (
            "upper",
            "lower",
            "strip",
            "lstrip",
            "rstrip",
            "replace",
            "removeprefix",
            "removesuffix",
            "zfill",
            "expandtabs",
            "ljust",
            "rjust",
            "center",
            "title",
            "capitalize",
            "swapcase",
            "casefold",
        ):
            callee_name = "str." + name
            tag = MIR_S
        elif name in ("find", "rfind", "count", "index", "rindex"):
            callee_name = "str." + name
            tag = MIR_W
        elif name in (
            "isdigit",
            "isdecimal",
            "isnumeric",
            "isprintable",
            "istitle",
            "isidentifier",
            "isascii",
            "isalpha",
            "isalnum",
            "isspace",
            "isupper",
            "islower",
        ):
            callee_name = "str." + name
            tag = MIR_B
        else:
            callee_name = "str." + name
            tag = MIR_P
        callee_vid: int = self.builder.add_callee(callee_name)
        dst: int = self.builder.emit_call(callee_vid, values, tag)
        marker_name: str = callee_rkind + "." + name if callee_rkind in ("int", "float") else name
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = "method:" + marker_name
        return dst

    def emit_container_repr(self, expr: Dict[str, Any]) -> int:
        """A `print` container repr call: a marked `MIR_CALL`.

        The container and the kind-tag constants evaluate left to right;
        the `abi ` marker carries the `ps_*_repr` symbol, the same
        convention `emit_module_call` uses for the `bin`/`hex`/`oct`
        forms, and the result is the str the `_buf_out` ABI produces.
        """
        callee: Dict[str, Any] = tacc(expr, "callee")
        name: str = tacc(callee, "name")
        symbol: str = tacc(expr, "symbol")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        values: list[int] = []
        for arg in args:
            values.append(self.emit_expr(arg))
        callee_vid: int = self.builder.add_callee(name)
        dst: int = self.builder.emit_call(callee_vid, values, MIR_S)
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = f"abi {symbol}"
        return dst

    def emit_module_call(self, expr: Dict[str, Any]) -> int:
        """An admitted `builtins` module call: a marked `MIR_CALL`.

        These calls carry the runtime symbol on the IR record and lower
        through the direct emitter's generic `_emit_abi` walk, so the
        marker carries the symbol (`abi <symbol>`) and the result tag is
        the call's return kind (`MIR_S` for the str-returning forms,
        `MIR_W` for `int`).
        """
        callee: Dict[str, Any] = tacc(expr, "callee")
        name: str = tacc(callee, "name")
        symbol: str = tacc(expr, "symbol")
        args: list[Dict[str, Any]] = tacc(expr, "args")
        arg: Dict[str, Any] = args[0]
        value: int = self.emit_expr(arg)
        etype: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(etype, "kind")
        tag: int = MIR_S if tkind == "str" else MIR_W
        callee_vid: int = self.builder.add_callee(name)
        dst: int = self.builder.emit_call(callee_vid, [value], tag)
        self.builder.fn.helpers[len(self.builder.fn.ops) - 1] = f"abi {symbol}"
        return dst

    def is_none(self, expr: Dict[str, Any]) -> bool:
        """True when the expression's value is the None singleton.

        None is not a runtime value: the direct path emits no code for a
        None const and reads no slot for a None local, so the slice skips
        the same nodes.
        """
        typ: Dict[str, Any] = tacc(expr, "type")
        kind: str = tacc(typ, "kind")
        return kind == "none"

    def emit_const(self, expr: Dict[str, Any]) -> int:
        typ: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(typ, "kind")
        # The IR's const payload is the source spell: int and float consts
        # carry a str, bool consts a bool, so each arm reads the payload at
        # its own proven type and converts where the pool wants a number.
        if tkind == "int":
            raw: str = tacc(expr, "value")
            return self.builder.const_w(int(raw))
        if tkind == "float":
            raw: str = tacc(expr, "value")
            return self.builder.const_d(float(raw))
        if tkind == "bool":
            bval: bool = tacc(expr, "value")
            return self.builder.const_b(1 if bval else 0)
        if tkind == "str":
            sval: str = tacc(expr, "value")
            # A str constant materializes through a copy instruction, not
            # a bare pool reference: the copy sits in the instruction
            # stream at the point the direct emitter's `emit_expr` ran,
            # so the `%ps.str` insertvalue lines land in evaluation
            # order against the slot reads around them. A deferred
            # constant would materialize at its consumer, after every
            # operand's instructions, which reorders the lines whenever
            # a constant precedes a name read (`"a" == s`).
            return self.builder.emit_copy(self.builder.const_s(sval), MIR_S)
        raise MirLowerError(f"the MIR leaf slice cannot lower a {tkind} constant")

    def emit_binary(self, expr: Dict[str, Any]) -> int:
        left = self.emit_expr(tacc(expr, "left"))
        right = self.emit_expr(tacc(expr, "right"))
        typ: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(typ, "kind")
        op: str = tacc(expr, "op")
        if tkind == "int":
            mir_op = _W_BINOPS.get(op)
            if mir_op is not None:
                return self.builder.emit_val(mir_op, left, right, MIR_W)
            return self.emit_helper(_W_HELPER_OPS[op], MIR_W, left, right)
        if tkind == "float":
            mir_op = _D_BINOPS.get(op)
            if mir_op is not None:
                return self.builder.emit_val(mir_op, left, right, MIR_D)
            return self.emit_helper(_D_HELPER_OPS[op], MIR_D, left, right)
        if tkind == "str":
            # `+` is the only admitted str binary: the direct path's
            # `helper_call("strconcat", ...)` spelling rides the same
            # helper-copy convention.
            return self.emit_helper("strconcat", MIR_S, left, right)
        raise MirLowerError(f"the MIR leaf slice cannot lower {op} on {tkind}")

    def emit_cast(self, expr: Dict[str, Any]) -> int:
        """An `int_to_float` cast: `MIR_EXTWD`, the i64-to-double widen.

        The emitter renders it as `sitofp i64 <operand> to double`, the
        direct path's spelling for the same node.
        """
        op: str = tacc(expr, "op")
        if op != "int_to_float":
            raise MirLowerError(f"the MIR leaf slice cannot lower cast {op}")
        operand = self.emit_expr(tacc(expr, "value"))
        return self.builder.emit_val(MIR_EXTWD, operand, -1, MIR_D)

    def emit_helper(self, helper: str, tag: int, left: int, right: int) -> int:
        """A runtime-helper binary op, carried as a `MIR_COPY` with the

        helper recorded out of band. The MIR op vocabulary has no call op
        yet (calls are a later slice), so the copy instruction's index maps
        to the helper name on the function; the emitter renders it as
        `call <tag> @ps.<name>` and needs the operands only. The copy's
        result type rides `arg2` (the `emit_copy` convention), so the
        verifier's type walk stays true to the value's tag.
        """
        vid = self.builder.emit_val(MIR_COPY, left, right, tag)
        index = len(self.builder.fn.ops) - 1
        # `helpers` carries (helper, tag): the copy's arg1/arg2 hold the
        # operands, so the result tag lives beside the helper name.
        tset(self.builder.fn.helpers, index, f"{helper} {tag}")
        return vid

    def emit_str_slice_compare_fast(self, expr: Dict[str, Any]) -> int | None:
        """The MIR lane of the step-1 slice-equality fast path.

        The synthetic runtime call keeps the same argument evaluation order
        as the materializing slice call. Runtime-call emission consumes the
        str evaluation references after the borrow, so no slice backing is
        constructed or leaked.
        """
        okey: str = tacc(expr, "op")
        if okey not in ("==", "!="):
            return None
        lexpr: Dict[str, Any] = tacc(expr, "left")
        rexpr: Dict[str, Any] = tacc(expr, "right")
        if _type_kind(tacc(lexpr, "type")) != "str" or _type_kind(tacc(rexpr, "type")) != "str":
            return None
        if tacc(lexpr, "kind") != "call" or tget(lexpr, "symbol") != "ps_str_slice":
            return None
        args: list[Dict[str, Any]] = tacc(lexpr, "args")
        if len(args) != 6:
            return None
        step: Dict[str, Any] = args[5]
        if tacc(step, "kind") != "const" or str(tacc(step, "value")) != "1":
            return None
        # The constant step has no evaluation effect; inspecting it is enough.
        values: list[int] = []
        for arg in args[:5]:
            values.append(self.emit_expr(arg))
        values.append(self.emit_expr(rexpr))
        rt_vid: int = self.builder.add_callee("rt:ps_str_slice_eq")
        flag: int = self.builder.emit_call(rt_vid, values, MIR_B)
        if okey == "!=":
            return self.builder.emit_val(MIR_NOTB, flag, -1, MIR_B)
        return flag

    def emit_compare(self, expr: Dict[str, Any]) -> int:
        lexpr: Dict[str, Any] = tacc(expr, "left")
        rexpr: Dict[str, Any] = tacc(expr, "right")
        okey0: str = tacc(expr, "op")
        mixed = _int_float_operands(lexpr, rexpr)
        if mixed is not None:
            # An int against a float compares exactly the way CPython does:
            # widening the int side rounds past 2**53, so the scalar ops
            # cannot answer it. The runtime helper carries the direct
            # path's exact algorithm; the operands normalize int-first and
            # the operator flips when the source had the float on the left.
            int_expr, float_expr, int_left = mixed
            op = okey0 if int_left else _FLIP[okey0]
            a = self.emit_expr(int_expr)
            f = self.emit_expr(float_expr)
            return self.emit_helper("ifcmp_" + _IFCMP_NAMES[op], MIR_B, a, f)
        fast = self.emit_str_slice_compare_fast(expr)
        if fast is not None:
            return fast
        left = self.emit_expr(lexpr)
        right = self.emit_expr(rexpr)
        ltyp: Dict[str, Any] = tacc(lexpr, "type")
        kind: str = tacc(ltyp, "kind")
        okey: str = okey0
        if kind == "str":
            # `ps_str_cmp` returns an i32 ordering; the direct path
            # compares it to 0 with `icmp`. The helper copy's name
            # carries the predicate to the emitter, which renders the
            # extractvalue/call/icmp sequence the direct path emits.
            helper = "str_cmp_" + _STR_CMPS[okey]
            return self.emit_helper(helper, MIR_B, left, right)
        table: Dict[str, int] = _D_CMPOPS if kind == "float" else _W_CMPOPS
        mir_op: int = table[okey]
        return self.builder.emit_val(mir_op, left, right, MIR_B)

    def emit_contains(self, expr: Dict[str, Any]) -> int:
        """A str `in`/`not in`: a marked helper `MIR_COPY`.

        The direct path evaluates the needle before the haystack, then
        emits the `_buf_parts` extracts, the `ps_str_find` call and the
        `icmp sge`; `not in` adds the `xor i1` tail. The helper copy's
        operands carry (hay, needle) and its name carries the negation,
        the same out-of-band convention the compare helpers use.
        """
        needle: int = self.emit_expr(tacc(expr, "needle"))
        hay: int = self.emit_expr(tacc(expr, "hay"))
        negated: bool = tacc(expr, "negated")
        hay_kind: str = _type_kind(tacc(tacc(expr, "hay"), "type"))
        if hay_kind == "dict":
            # A dict membership test: `MIR_MAP_HAS` reads (hay, needle)
            # and produces the bool flag; `not in` folds through
            # `MIR_NOTB`, the direct path's `xor i1` tail.
            hay_type: Dict[str, Any] = tacc(tacc(expr, "hay"), "type")
            return self._emit_map_contains(hay, needle, negated, tacc(hay_type, "key"))
        if hay_kind == "list":
            return self._emit_seq_contains(expr, hay, needle, negated)
        helper: str = "str_ncontains" if negated else "str_contains"
        return self.emit_helper(helper, MIR_B, hay, needle)

    def _emit_map_contains(self, hay: int, needle: int, negated: bool, key_type: Dict[str, Any]) -> int:
        """A dict `in`/`not in`: `MIR_MAP_HAS` plus the `not` fold.

        The direct path emits `ps_map_has` then `icmp ne` for `in`, and
        an `xor i1` for `not in`; the MIR keeps the same shape — the op
        produces the un-negated flag and a `MIR_NOTB` folds the
        negation, rendering the same `xor i1 flag, true` line."""
        flag: int = self.builder.emit_val(MIR_MAP_HAS, hay, needle, MIR_B)
        _mark_tuple_key(self.builder.fn, len(self.builder.fn.ops) - 1, key_type)
        if not negated:
            return flag
        return self.builder.emit_val(MIR_NOTB, flag, -1, MIR_B)

    def _emit_seq_contains(self, expr: Dict[str, Any], hay: int, needle: int, negated: bool) -> int:
        """A sequence `in`/`not in`: the runtime scan/index helper the
        direct path calls, carried as an `rt:` call. The element kind
        picks the helper exactly like the direct path: i64 for the
        int-shaped cells, f64 for float, the buffer scan for str/bytes -
        the str argument's (length, data) render order is the helper's
        parameter order. The i32 result renders the flag through the
        bool tag's `icmp ne`; `not in` folds through `MIR_NOTB`.
        """
        elem_t: Dict[str, Any] = tacc(tacc(tacc(expr, "hay"), "type"), "elem")
        ekind: str = _type_kind(elem_t)
        symbol: str = "ps_seq_has_buf"
        if ekind == "int":
            symbol = "ps_seq_has_i64"
        elif ekind == "float":
            symbol = "ps_seq_has_f64"
        callee: int = self.builder.add_callee("rt:" + symbol)
        flag: int = self.builder.emit_call(callee, [hay, needle], MIR_B)
        if not negated:
            return flag
        return self.builder.emit_val(MIR_NOTB, flag, -1, MIR_B)

    def emit_unary(self, expr: Dict[str, Any]) -> int:
        operand = self.emit_expr(tacc(expr, "operand"))
        op: str = tacc(expr, "op")
        typ: Dict[str, Any] = tacc(expr, "type")
        tkind: str = tacc(typ, "kind")
        if op == "not":
            return self.builder.emit_val(MIR_NOTB, operand, -1, MIR_B)
        if op == "-" and tkind == "int":
            return self.builder.emit_val(MIR_NEGW, operand, -1, MIR_W)
        if op == "~" and tkind == "int":
            # `~x` is `x ^ -1`: the direct path spells it `xor i64 v, -1`,
            # which a `MIR_XORW` against the interned -1 const renders
            # byte for byte.
            minus_one = self.builder.const_w(-1)
            return self.builder.emit_val(MIR_XORW, operand, minus_one, MIR_W)
        if op == "-" and tkind == "float":
            return self.builder.emit_val(MIR_NEGD, operand, -1, MIR_D)
        raise MirLowerError(f"the MIR leaf slice cannot lower {op} on {tkind}")


def lower_function(
    fn: Dict[str, Any],
    callees: Dict[str, Dict[str, Any]] | None = None,
    outline_base: int = 0,
    module_fns: Dict[str, Dict[str, Any]] | None = None,
) -> MirFunction:
    """Lower one in-slice IR function to MIR. `supported_fn` must hold.

    `callees` is the admitted callee table (name -> IR function record);
    a call lowers to a `MIR_CALL` only when its name is in it, so a
    function with no calls needs no table. `module_fns` is the module's
    full function-name table when the caller has one: a call naming a
    name outside it is the admitted non-module callee. `outline_base`
    seeds the `ps.try.N` counter with the outlines earlier module
    functions consumed.
    """
    table: Dict[str, Dict[str, Any]] = {}
    if callees is not None:
        table = callees
    return _FnLowerer(fn, table, outline_base, module_fns).run()


def lower_module(module: Dict[str, Any]) -> MirModule:
    """Lower every in-slice function; out-of-slice functions are skipped.

    The skipped names come back on `module.skipped` so the emitter can
    refuse a module whose entry the slice cannot lower, instead of
    silently emitting a module without it.

    The callee table: a call in an in-slice body must name a plain
    module-level user function that itself lowers clean, with an arity
    matching the call, so the lowerer can pack the callee as a call and
    the emitter can resolve the symbol. A function a callee names but
    that is out of the slice itself drags its callers out (pairwise,
    transitively). Pass two is a greatest fixpoint: it starts from every
    plain-shape candidate and drops any whose callee set leaves the
    candidate pool, so recursion cycles (a self-call, or mutual
    recursion) stay admitted while a caller of a function that is out of
    the slice by its own shape is still dragged out.
    """
    # The typed-HIR boundary: bodies arrive as dict IR and become typed
    # records here, once per compile. The shells stay dicts (the migration
    # types them upstream); tacc reads both spellings, so the lane below
    # is representation-blind. Shallow copies: the module dict is shared
    # with the direct emitter, which still reads dict bodies.
    typed: Dict[str, Any] = dict(module)
    typed_fns: list[Dict[str, Any]] = []
    for _fn in tacc(typed, "functions"):
        _fn_copy: Dict[str, Any] = dict(_fn)
        tset(_fn_copy, "body", dict_to_node(tacc(_fn, "body")))
        typed_fns.append(_fn_copy)
    tset(typed, "functions", typed_fns)
    module = typed
    fns: list[Dict[str, Any]] = tacc(module, "functions")
    # Pass one: plain-shape candidates by name. A later def shadows an
    # earlier one only if names repeat, which the lowerer refuses
    # upstream; the dict keeps the first.
    by_name: Dict[str, Dict[str, Any]] = {}
    module_fns: Dict[str, Dict[str, Any]] = {}
    for fn in fns:
        fname: str = tacc(fn, "name")
        if fname not in module_fns:
            tset(module_fns, fname, fn)
        if fname not in by_name and supported_fn(fn):
            tset(by_name, fname, fn)
    # Pass two: greatest fixpoint of "every callee is a candidate". Each
    # round rebuilds the admitted set from the survivors of the previous
    # one (the self-host subset has no `del` or `dict()`/`list()` calls),
    # so a caller of a dropped callee drops in the next round.
    admitted: Dict[str, Dict[str, Any]] = by_name
    settling: bool = True
    while settling:
        settling = False
        kept: Dict[str, Dict[str, Any]] = {}
        for fname in admitted:
            fn = admitted[fname]
            if _calls_in_slice(tacc(fn, "body"), admitted, module_fns):
                tset(kept, fname, fn)
            else:
                settling = True
        admitted = kept
    functions: list[MirFunction] = []
    skipped: list[str] = []
    # The `ps.try.N` counter runs across the whole module in emission
    # order: every function's body contributes its outline cost before
    # the next function's first try names its symbol.
    outline_base: int = 0
    for fn in fns:
        fname2: str = tacc(fn, "name")
        fn_admitted: Dict[str, Any] | None = admitted.get(fname2)
        if fn_admitted is not None and supported_module_fn(fn, admitted, module_fns):
            functions.append(_FnLowerer(fn, admitted, outline_base, module_fns).run())
        else:
            skipped.append(fname2)
        outline_base = outline_base + _mir_list_cost(_mir_items(fn, "body"))
    source: str = tacc(module, "sourceFile")
    entry: str = tacc(module, "entry")
    mir_module: MirModule = MirModule(source_file=source, functions=functions, entry=entry)
    mir_module.skipped = skipped
    return mir_module
