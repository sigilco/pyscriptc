# SPDX-License-Identifier: Apache-2.0
"""Compile-time constant evaluation over the dict IR (issue #1773, phase 1).

pyscriptc hand-implements compile-time evaluation as N special cases —
the static fold of builtin calls (`restlower/_folds.py`), the module-scope
constant folder (`lower/_stdlib.py::_module_fold`), the argparse constant
resolver, the dataclass flag reader. Each is a partial evaluator for one
position. This module is the consolidation: one algebra for "what does
this constant expression evaluate to", consumed by every position that
needs a compile-time answer.

The design commitments come from the research verdict on the issue:

- **The evaluated language is the pyscriptc subset, not Python.** The
  evaluator reads the dict IR the lowering pipeline already produces, so
  there is exactly one implementation of what `1 + 2` means — the
  lowering's — and this module only *executes* it when every input is a
  closed constant.
- **Fence-on-unknown, never a miscompile.** Every node shape outside the
  evaluated set, and every operation whose CPython answer the subset
  cannot reproduce exactly, returns MISSING. A missed fold is a runtime
  computation with the same answer; a wrong fold is a miscompile.
- **No error folding.** An operation that raises at runtime (division by
  zero, `chr` out of range) must raise at runtime — the exception can be
  caught, so folding it into a compile-time answer would change the
  program. Anything that raises returns MISSING.
- **i64 fidelity.** The subset's int is i64 where CPython's is arbitrary
  precision. A fold whose result escapes the i64 range would print a
  different answer than the runtime arithmetic, so the int algebra folds
  only when the result fits — where the two semantics agree exactly.

The first slice covers the scalar algebra: const nodes, unary `+`/`-`/
`not`, numeric binary operators, comparisons, and str/bytes concat.
Containers and the builtin-call table land with the consumer migrations
that need them.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc._irnode import IrNode
from pyscriptc.tacc import tget, tset

#: The no-fold sentinel. A distinct object rather than None because None
#: is itself a constant value (`type(None)` nodes fold to it).
MISSING: dict[str, str] = {"sentinel": "ctfe-missing"}

#: The i64 range the subset's int arithmetic wraps at. A fold staying
#: inside these bounds agrees with both CPython's bigint semantics and
#: the runtime's machine arithmetic; outside them the two can diverge,
#: so the fold refuses.
_I64_MIN = -(2**63)
_I64_MAX = 2**63 - 1


def _in_i64(value: int) -> bool:
    return _I64_MIN <= value <= _I64_MAX


def _node_kind(node: Any) -> str:
    if not isinstance(node, (dict, IrNode)):
        return ""
    kind = tget(node, "kind")
    return kind if isinstance(kind, str) else ""


def const_value(node: dict[str, Any]) -> Any:
    """The Python scalar a const node carries, or MISSING.

    The dict IR encodes the payload by the node's type kind: ints as
    decimal strings (JSON cannot round a big int), floats as their repr
    string, str as itself, bytes as the Latin-1 decoding, bools as real
    Python bools, none as None. Non-Latin-1 str data never reaches a
    const node — the literal path fences it first.
    """

    if _node_kind(node) != "const":
        return MISSING
    typ = tget(node, "type")
    if not isinstance(typ, dict) and not hasattr(typ, "kind"):
        return MISSING
    kind = tget(typ, "kind")
    value = tget(node, "value")
    if kind == "int" and isinstance(value, str):
        body = value[1:] if value.startswith("-") else value
        if body and body.isdigit():
            return int(value)
        return MISSING
    if kind == "float" and isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return MISSING
    if kind == "str" and isinstance(value, str):
        return value
    if kind == "bytes" and isinstance(value, str):
        return value.encode("latin1")
    if kind == "bool" and isinstance(value, bool):
        return value
    if kind == "none":
        return None
    return MISSING


#: The int binary operators the algebra evaluates. `%` and `//` follow
#: CPython's floor semantics, which the runtime reproduces — the fold
#: uses Python's own operators, so the two agree by construction.
_INT_BINOPS = frozenset({"+", "-", "*", "//", "%", "**", "<<", ">>", "|", "&", "^"})

#: The float operators. `/` is float-only in the subset's lowering (int
#: division is `//`), and the int operands of a mixed operation lift
#: through the same sitofp the lowering emits, so the fold computes in
#: exact IEEE doubles either way.
_FLOAT_BINOPS = frozenset({"+", "-", "*", "/", "//", "%", "**"})


def _eval_int_binop(op: str, left: int, right: int) -> Any:
    """The int arithmetic fold, or MISSING when the operation raises at
    runtime or escapes the i64 agreement range.

    `**` caps the exponent the way a latency budget would: `2 ** (2**40)`
    is a compile-time hang the evaluator must never perform. The runtime
    loop would take the same eternity, but compile time is user-facing
    latency in a way a program's own runtime is not — the fence is the
    honest answer, and CPython semantics survives because the operation
    computes at runtime instead.
    """

    if isinstance(left, bool) or isinstance(right, bool):
        # bool arithmetic is a subset fence (PS2004) — but the bitwise
        # operators on two bools are not arithmetic: CPython evaluates
        # `True & False` to the bool False, exact in both engines, and the
        # module-scope fold positions already answer it today. Only the
        # bool-bool bitwise spelling folds; a mixed operand or any other
        # operator is the fence's shape, and the evaluator answers MISSING
        # rather than compute on a shape the lowering refused.
        if isinstance(left, bool) and isinstance(right, bool) and op in {"|", "&", "^"}:
            if op == "|":
                return left | right
            if op == "&":
                return left & right
            return left ^ right
        return MISSING
    try:
        if op == "+":
            result = left + right
        elif op == "-":
            result = left - right
        elif op == "*":
            result = left * right
        elif op == "//" or op == "%":
            if right == 0:
                return MISSING
            result = left // right if op == "//" else left % right
        elif op == "**":
            # Negative exponents produce floats in CPython, which the int
            # pow lowering does not spell; a huge exponent is a latency
            # bomb. Both refuse.
            if right < 0 or right > 64:
                return MISSING
            result = left**right
        elif op == "<<":
            if right < 0 or right > 63:
                return MISSING
            result = left << right
        elif op == ">>":
            if right < 0:
                return MISSING
            result = left >> right
        elif op == "|":
            result = left | right
        elif op == "&":
            result = left & right
        elif op == "^":
            result = left ^ right
        else:
            return MISSING
    except (OverflowError, ValueError, ZeroDivisionError):
        return MISSING
    if not _in_i64(result):
        return MISSING
    return result


def _eval_float_binop(op: str, left: float, right: float) -> Any:
    """The float arithmetic fold. IEEE doubles are exact in both engines,
    so the only refusals are the runtime errors: division by zero, and
    `0.0 ** negative` which raises the same way."""

    try:
        if op == "+":
            return left + right
        if op == "-":
            return left - right
        if op == "*":
            return left * right
        if op == "/":
            if right == 0.0:
                return MISSING
            return left / right
        if op == "//":
            if right == 0.0:
                return MISSING
            return left // right
        if op == "%":
            if right == 0.0:
                return MISSING
            return left % right
        if op == "**":
            if left == 0.0 and right < 0:
                return MISSING
            result = left**right
            # inf/inf-and-nan edges are exact in both engines, but an
            # overflow raises OverflowError in CPython's pow — refuse it.
            return result
    except (OverflowError, ValueError, ZeroDivisionError):
        return MISSING
    return MISSING


def _eval_repetition(op: str, left: Any, right: Any) -> Any:
    """`seq * n` / `n * seq` on str and bytes. The fold caps the result
    size: compile time is user-facing latency and the binary carries the
    bytes, so a repetition past the cap computes at runtime instead —
    same answer, no compile-time blowup. Negative counts empty the
    sequence, exactly CPython."""

    if op != "*":
        return MISSING
    for seq, count in ((left, right), (right, left)):
        if isinstance(count, bool) or not isinstance(count, int):
            continue
        if not isinstance(seq, (str, bytes)):
            continue
        if count <= 0:
            return type(seq)()
        if len(seq) * count > _REPETITION_CAP:
            return MISSING
        return seq * count
    return MISSING


#: The repetition cap in bytes: generous enough for any honest constant
#: (padding, separators, tables), small enough that a pathological
#: `x * 10**8` cannot turn compile time into a memory event.
_REPETITION_CAP = 1 << 20


def const_payload(value: Any) -> tuple[str, str] | None:
    """The (kind, payload-string) a Python scalar spells as a const node,
    or None when the value has no literal spelling in the subset — the
    emission direction of the algebra, inverse to `const_value`.

    Ints encode as decimal strings, floats as their repr, str as itself,
    bytes as the Latin-1 decoding, bools as the true/false words, none as
    the empty payload. Non-Latin-1 text has no spelling (the literal path
    fences it), and containers stay the callers' own shapes.
    """

    if isinstance(value, bool):
        return ("bool", "true" if value else "false")
    if isinstance(value, int):
        return ("int", str(value))
    if isinstance(value, float):
        return ("float", repr(value))
    if isinstance(value, str):
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value) or any(ord(ch) > 0xFF for ch in value):
            return None
        return ("str", value)
    if isinstance(value, bytes):
        try:
            return ("bytes", value.decode("latin1"))
        except UnicodeDecodeError:
            return None
    if value is None:
        return ("none", "")
    return None


def materialize(value: Any, span: dict[str, Any]) -> Any:
    """The dict-IR node spelling a compile-time value as a literal, or MISSING.

    The inverse of `const_value` extended to containers: scalars become
    const nodes in the encoding the literals use, containers become nested
    display nodes whose leaves are consts. The conversion knows nothing
    about who computed the value — a materialized table splices wherever a
    hand-written literal would stand, and nothing downstream knows the
    difference.

    Containers must be homogeneous and non-empty: the subset types a list
    by its elements, and an empty display carries no element type to spell
    (the consumer that knows the annotation can still splice — that is the
    consumer's own type ascription, not the conversion's). Tuples, sets
    and mixed containers have no spelling yet and answer MISSING.
    """

    payload = const_payload(value)
    if payload is not None:
        from pyscriptc import _irnode as _ir

        kind, text = payload
        ptag = {
            "str": _ir.P_STR,
            "int": _ir.P_INT,
            "float": _ir.P_FLOAT,
            "bool": _ir.P_BOOL,
            "bytes": _ir.P_BYTES,
            "none": _ir.P_NONE,
        }[kind]
        return _ir.const_node(ptag, text, _ir.t_leaf(kind), _mk_span_of(span))
    if isinstance(value, list):
        if not value:
            return MISSING
        elems = [materialize(item, span) for item in value]
        if any(elem is MISSING for elem in elems):
            return MISSING
        first_t = tget(elems[0], "type")
        if any(tget(elem, "type") != first_t for elem in elems):
            return MISSING
        from pyscriptc import _irnode as _ir
        from pyscriptc.tirserde import dict_to_node, dict_to_type

        return _ir.list_lit(
            [dict_to_node(elem) for elem in elems],
            _ir.t_list(dict_to_type(first_t)),
            _mk_span_of(span),
        )
    if isinstance(value, dict):
        if not value:
            return MISSING
        pairs = []
        for key, item in value.items():
            key_node = materialize(key, span)
            item_node = materialize(item, span)
            if key_node is MISSING or item_node is MISSING:
                return MISSING
            pairs.append((key_node, item_node))
        key_t = tget(pairs[0][0], "type")
        val_t = tget(pairs[0][1], "type")
        if any(tget(k, "type") != key_t or tget(v, "type") != val_t for k, v in pairs):
            return MISSING
        from pyscriptc import _irnode as _ir
        from pyscriptc.tirserde import dict_to_node, dict_to_type

        return _ir.dict_lit(
            [_ir.Pair(dict_to_node(k), dict_to_node(v)) for k, v in pairs],
            _ir.t_dict(dict_to_type(key_t), dict_to_type(val_t)),
            _mk_span_of(span),
        )
    return MISSING


def _mk_span_of(span: dict[str, Any]) -> Any:
    """The typed span the node constructors take, from the dict spelling."""
    from pyscriptc.tirserde import dict_to_span

    return dict_to_span(span)


#: The comparison operators over scalars. `is`/`is not` fold only on the
#: singletons (None) and small-cached values — CPython's identity semantics
#: for general objects are implementation-defined, so the fold refuses
#: anything but the comparisons where identity is semantic.
_COMPARE_OPS = frozenset({"==", "!=", "<", "<=", ">", ">="})


def evaluate(node: Any) -> Any:
    """The constant value of a dict-IR expression node, or MISSING.

    The walker is total: any shape outside the scalar algebra answers
    MISSING without consulting the caller, so a new lowering shape can
    never produce a wrong compile-time answer — at worst it misses a fold
    the algebra could have taken, which is the runtime computation the
    program already had.
    """

    kind = _node_kind(node)
    if kind == "const":
        return const_value(node)
    if kind == "unary":
        op = tget(node, "op")
        operand = evaluate(tget(node, "operand"))
        if operand is MISSING:
            return MISSING
        if op == "not":
            # Truthiness is the one operation every scalar agrees on in
            # both engines: empty str/bytes, zero, None, False.
            return not operand
        if op in {"-", "+"}:
            if isinstance(operand, bool) or not isinstance(operand, (int, float)):
                return MISSING
            if op == "+":
                return operand
            result = -operand
            if isinstance(result, int) and not _in_i64(result):
                return MISSING
            return result
        if op == "~":
            if isinstance(operand, bool) or not isinstance(operand, int):
                return MISSING
            result = ~operand
            return result if _in_i64(result) else MISSING
        return MISSING
    if kind == "binary":
        op = tget(node, "op")
        left = evaluate(tget(node, "left"))
        right = evaluate(tget(node, "right"))
        if left is MISSING or right is MISSING:
            return MISSING
        if isinstance(left, int) and isinstance(right, int):
            # bools enter the algebra too: `_eval_int_binop` refuses bool
            # arithmetic but answers the bool-bool bitwise spelling, which
            # is exact in both engines.
            if op in _INT_BINOPS:
                return _eval_int_binop(op, left, right)
            if op == "/" and not isinstance(left, bool) and not isinstance(right, bool):
                # `/` on ints lifts both sides to float in the lowering;
                # the fold reproduces the lift exactly.
                return _eval_float_binop("/", float(left), float(right))
            return MISSING
        if (
            isinstance(left, (int, float))
            and isinstance(right, (int, float))
            and not isinstance(left, bool)
            and not isinstance(right, bool)
        ):
            if op in _FLOAT_BINOPS:
                return _eval_float_binop(op, float(left), float(right))
            return MISSING
        if op == "+" and isinstance(left, str) and isinstance(right, str):
            return left + right
        if op == "+" and isinstance(left, bytes) and isinstance(right, bytes):
            return left + right
        rep = _eval_repetition(op, left, right)
        if rep is not MISSING:
            return rep
        return MISSING
    if kind == "compare":
        op = tget(node, "op")
        if op not in _COMPARE_OPS:
            return MISSING
        left = evaluate(tget(node, "left"))
        right = evaluate(tget(node, "right"))
        if left is MISSING or right is MISSING:
            return MISSING
        # Comparisons fold only inside one scalar family: CPython's `1 ==
        # 1.0` cross-type equality is exact, but ordering comparisons
        # across str/int raise TypeError at runtime, which must survive.
        try:
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            if type(left) is not type(right) and not (
                isinstance(left, (int, float)) and isinstance(right, (int, float))
            ):
                return MISSING
            if op == "<":
                return left < right
            if op == "<=":
                return left <= right
            if op == ">":
                return left > right
            if op == ">=":
                return left >= right
        except TypeError:
            return MISSING
        return MISSING
    return MISSING


def evaluate_ast(node: Any, resolve: Any = None) -> Any:
    """The constant value of an AST expression, or MISSING.

    The pre-lowering frontend over the same algebra (issue #1773): the
    positions that read constants before the lowering pipeline runs —
    enum member collection, module-scope folding, dataclass field flags —
    cannot consume IR because lowering has not happened yet. They share
    the algebra through this walker instead, so `1 + 2` means the same
    thing in every position of the compiler.

    `resolve`, when given, answers a bare `ast.Name` or an `ast.Attribute`
    with its constant value (or MISSING): the caller owns the scope —
    module constants, imported bindings, class attributes — and the
    evaluator owns the algebra. `len` of a compile-time-sized value is the one call the
    algebra answers — a fact of the value itself; every other call and shape
    answers MISSING, and the positions keep their existing fences for them.

    The operator implementations are the IR walker's own: one semantics,
    two frontends.
    """

    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, (int, float, str, bytes, bool)) or value is None:
            if isinstance(value, int) and not isinstance(value, bool) and not _in_i64(value):
                # A literal outside the machine range is not a value the
                # subset can spell at runtime either; the fold refuses it
                # rather than bake in an answer the arithmetic could not
                # reproduce.
                return MISSING
            return value
        return MISSING
    if isinstance(node, (ast.Name, ast.Attribute)) and resolve is not None:
        return resolve(node)
    if isinstance(node, ast.UnaryOp):
        operand = evaluate_ast(node.operand, resolve)
        if operand is MISSING:
            return MISSING
        if isinstance(node.op, ast.Not):
            return not operand
        if isinstance(node.op, (ast.UAdd, ast.USub)):
            if isinstance(operand, bool) or not isinstance(operand, (int, float)):
                return MISSING
            if isinstance(node.op, ast.UAdd):
                return operand
            result = -operand
            if isinstance(result, int) and not _in_i64(result):
                return MISSING
            return result
        if isinstance(node.op, ast.Invert):
            if isinstance(operand, bool) or not isinstance(operand, int):
                return MISSING
            result = ~operand
            return result if _in_i64(result) else MISSING
        return MISSING
    if isinstance(node, ast.BinOp):
        left = evaluate_ast(node.left, resolve)
        right = evaluate_ast(node.right, resolve)
        if left is MISSING or right is MISSING:
            return MISSING
        if isinstance(left, int) and isinstance(right, int):
            op = _AST_BINOP_SYMBOLS.get(type(node.op))
            if op is None:
                return MISSING
            if op in _INT_BINOPS:
                return _eval_int_binop(op, left, right)
            if op == "/" and not isinstance(left, bool) and not isinstance(right, bool):
                return _eval_float_binop("/", float(left), float(right))
            return MISSING
        if (
            isinstance(left, (int, float))
            and isinstance(right, (int, float))
            and not isinstance(left, bool)
            and not isinstance(right, bool)
        ):
            op = _AST_BINOP_SYMBOLS.get(type(node.op))
            if op in _FLOAT_BINOPS:
                return _eval_float_binop(op, float(left), float(right))
            return MISSING
        if isinstance(node.op, ast.Add) and isinstance(left, str) and isinstance(right, str):
            return left + right
        if isinstance(node.op, ast.Add) and isinstance(left, bytes) and isinstance(right, bytes):
            return left + right
        if isinstance(node.op, ast.Mult):
            rep = _eval_repetition("*", left, right)
            if rep is not MISSING:
                return rep
        return MISSING
    if isinstance(node, ast.BoolOp):
        # Short-circuit semantics: the value is the last evaluated
        # operand, and evaluation stops at the deciding one. Every operand
        # must fold — an unknown later operand means the answer depends on
        # runtime truthiness the evaluator cannot see.
        result: Any = MISSING
        for value_node in node.values:
            result = evaluate_ast(value_node, resolve)
            if result is MISSING:
                return MISSING
            truthy = bool(result)
            if isinstance(node.op, ast.And) and not truthy:
                return result
            if isinstance(node.op, ast.Or) and truthy:
                return result
        return result
    if isinstance(node, ast.IfExp):
        test = evaluate_ast(node.test, resolve)
        if test is MISSING:
            return MISSING
        branch = node.body if test else node.orelse
        return evaluate_ast(branch, resolve)
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        op = _AST_COMPARE_SYMBOLS.get(type(node.ops[0]))
        if op is None or op not in _COMPARE_OPS:
            return MISSING
        left = evaluate_ast(node.left, resolve)
        right = evaluate_ast(node.comparators[0], resolve)
        if left is MISSING or right is MISSING:
            return MISSING
        try:
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            if type(left) is not type(right) and not (
                isinstance(left, (int, float)) and isinstance(right, (int, float))
            ):
                return MISSING
            if op == "<":
                return left < right
            if op == "<=":
                return left <= right
            if op == ">":
                return left > right
            if op == ">=":
                return left >= right
        except TypeError:
            return MISSING
        return MISSING
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len":
        # len of a compile-time-sized value: the only call the algebra
        # answers, because the length of a str/bytes constant is a fact of
        # the value itself — no function body enters the evaluation. Every
        # other call keeps the refusal: purity is a whole-program question
        # the expression algebra does not ask (the executor does).
        if node.keywords or len(node.args) != 1:
            return MISSING
        arg = evaluate_ast(node.args[0], resolve)
        if arg is MISSING:
            return MISSING
        if isinstance(arg, bool) or not isinstance(arg, (str, bytes)):
            # len of a scalar is a runtime TypeError — refusing keeps the
            # runtime shape, which raises exactly where CPython would.
            return MISSING
        return len(arg)
    return MISSING


_AST_BINOP_SYMBOLS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.Pow: "**",
    ast.LShift: "<<",
    ast.RShift: ">>",
    ast.BitOr: "|",
    ast.BitAnd: "&",
    ast.BitXor: "^",
}

_AST_COMPARE_SYMBOLS = {
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
}


# ---------------------------------------------------------------------------
# Phase 2 (issue #1774): statement execution over the dict IR.
#
# The expression algebra above answers "what constant does this expression
# fold to". The executor answers "what does this pure function compute":
# assignments, conditionals, loops, container mutation, and calls to other
# pure user functions, in the positions compile-time evaluation owns —
# class-creation shapes first. The same refusals bind everything: a node
# outside the executed set, a runtime error the program could catch, an
# int escaping i64, or a budget exhausted all answer MISSING, never a
# wrong compile-time value.
#
# The executed language is the *lowered* subset, which works in the
# executor's favour: the lowering already desugared `for` into cursor
# temporaries and `break` into flag assignments, so the statement set is
# assign / setitem / expr / if / while / return and nothing else.

#: Operations counted before the evaluation fences. Compile time is
#: user-facing latency; the budget sizes the worst case at milliseconds.
EXEC_FUEL = 20000

#: Call depth cap — recursion is legal in the evaluated subset as long as
#: it terminates inside the latency budget; the cap is the backstop.
EXEC_DEPTH = 64


class ClassToken:
    """A compile-time token standing for a class object in the executor's
    value domain (issue #1774, the decorator fold's enabling slice).

    Classes aren't values in the subset, so no spelled expression evaluates
    to one: tokens enter exactly one way — a consumer invoking a statically
    applied class decorator synthesizes the token for the class being
    created. The executor only handles tokens, never creates them. The
    token is pure compile-time datum: it never crosses into emitted code
    (materialize has no spelling for it, structurally), and equality is
    object identity, matching CPython's class-object semantics.
    """

    __slots__ = ("name", "qualname", "record")

    def __init__(self, name: str, qualname: str | None = None, record: Any = None) -> None:
        self.name = name
        self.qualname = qualname if qualname is not None else name
        # The class's static record, for consumers that need more than the
        # name strings. Never read by the executor itself.
        self.record = record


class InstanceToken:
    """A compile-time instance of a user class in the executor's value
    domain: the class name plus the mutable field store. Construction and
    the dunder protocol execute at compile time when the whole chain is
    compile-time-visible (the `__set_name__` fold's enabling slice). Like
    ClassToken it never crosses into emitted code: materialize has no
    spelling for it, so a value mentioning a token structurally cannot
    leak into constants. Equality is object identity."""

    __slots__ = ("cls", "fields")

    def __init__(self, cls: str) -> None:
        self.cls = cls
        self.fields: dict[str, Any] = {}


class ExecEnv:
    """One invocation's mutable store: the locals of the frame, the table
    of evaluatable functions, and the shared fuel/depth budget state."""

    def __init__(
        self,
        functions: Any = None,
        budget: list[int] | None = None,
        depth: int = 0,
        globals_table: dict[str, Any] | None = None,
    ) -> None:
        self.store: dict[str, Any] = {}
        self.functions = functions if functions is not None else {}
        self.budget = budget if budget is not None else [EXEC_FUEL]
        self.depth = depth
        # Module-level bindings the compile-time module object holds.
        # Shared by reference across every frame of one execution, exactly
        # like the runtime module — a mutation through one frame is visible
        # in every later read.
        self.globals = globals_table if globals_table is not None else {}

    def spend(self, cost: int = 1) -> bool:
        self.budget[0] -= cost
        return self.budget[0] >= 0


class _Return(Exception):
    def __init__(self, value: Any) -> None:
        super().__init__()
        self.value = value


def _truthy(value: Any) -> bool:
    # The truthiness every container and scalar agrees on in both engines.
    if isinstance(value, (list, dict, tuple, str, bytes)):
        return len(value) > 0
    return bool(value)


def evaluate_in(node: Any, env: ExecEnv) -> Any:
    """The value of a dict-IR expression inside an executing frame.

    Everything the closed algebra folds folds here untouched; the frame
    adds name resolution, container displays, subscript reads and calls.
    Values are host Python objects — ints fit-i64-checked at the operation
    sites, containers shared by reference exactly the way the subset's
    mutation semantics need.
    """

    if node is None or not isinstance(node, (dict, IrNode)):
        return MISSING
    kind = _node_kind(node)
    if kind == "name":
        # Temps the lowering introduces (`.ps_*`) are ordinary slots: the
        # desugared loop machinery rides them, so the executor must too.
        return env.store.get(tget(node, "id"), MISSING)
    if kind in {"const", "unary", "binary", "compare"}:
        # The closed forms delegate — except their operands may now read
        # the frame, so the closed algebra only applies when no name is
        # reachable. The cheap correct path: evaluate operands frame-aware
        # and apply the same operators here.
        return _eval_in_closed(node, env)
    if kind in {"list", "tuple"}:
        elems = []
        for item in tget(node, "elems", []):
            value = evaluate_in(item, env)
            if value is MISSING:
                return MISSING
            elems.append(value)
        return tuple(elems) if kind == "tuple" else elems
    if kind == "dict":
        pairs = {}
        for pair in tget(node, "pairs", []):
            key = evaluate_in(tget(pair, "key"), env)
            val = evaluate_in(tget(pair, "value"), env)
            if key is MISSING or val is MISSING:
                return MISSING
            try:
                tset(pairs, key, val)
            except TypeError:
                return MISSING
        return pairs
    if kind == "subscript":
        container = evaluate_in(tget(node, "value"), env)
        index = evaluate_in(tget(node, "index"), env)
        if container is MISSING or index is MISSING:
            return MISSING
        try:
            return container[index]
        except (KeyError, IndexError, TypeError):
            # A miss raises at runtime and the program may catch it — no
            # error folding, so the execution refuses whole.
            return MISSING
    if kind == "attr":
        owner = evaluate_in(tget(node, "value"), env)
        if owner is MISSING:
            return MISSING
        if isinstance(owner, ClassToken):
            # The registration-key shapes the decorator fold needs first.
            attr = tget(node, "name", "")
            if attr == "__name__":
                return owner.name
            if attr == "__qualname__":
                return owner.qualname
        if isinstance(owner, InstanceToken):
            # A field the constructor or the protocol already wrote; a
            # read of a field never written is a runtime AttributeError
            # the program could catch, so the execution refuses whole.
            return owner.fields.get(tget(node, "name", ""), MISSING)
        return MISSING
    if kind == "call":
        return _eval_call(node, env)
    return MISSING


def _eval_in_closed(node: Any, env: ExecEnv) -> Any:
    """The closed-algebra kinds with frame-aware operands: same operators,
    same refusal rules, the operands read through evaluate_in."""

    kind = _node_kind(node)
    if kind == "const":
        return const_value(node)
    if kind == "unary":
        operand = evaluate_in(tget(node, "operand"), env)
        if operand is MISSING:
            return MISSING
        # Reuse the closed unary table by routing through evaluate with a
        # constant-only spelling: cheaper to reimplement the three ops.
        op = tget(node, "op")
        if op == "not":
            return not _truthy(operand)
        if op in {"-", "+"}:
            if isinstance(operand, bool) or not isinstance(operand, (int, float)):
                return MISSING
            if op == "+":
                return operand
            result = -operand
            if isinstance(result, int) and not _in_i64(result):
                return MISSING
            return result
        if op == "~":
            if isinstance(operand, bool) or not isinstance(operand, int):
                return MISSING
            return ~operand if _in_i64(~operand) else MISSING
        return MISSING
    if kind == "binary":
        left = evaluate_in(tget(node, "left"), env)
        right = evaluate_in(tget(node, "right"), env)
        if left is MISSING or right is MISSING:
            return MISSING
        op = tget(node, "op")
        if isinstance(left, int) and isinstance(right, int):
            if op in _INT_BINOPS:
                return _eval_int_binop(op, left, right)
            if op == "/" and not isinstance(left, bool) and not isinstance(right, bool):
                return _eval_float_binop("/", float(left), float(right))
            return MISSING
        if (
            isinstance(left, (int, float))
            and isinstance(right, (int, float))
            and not isinstance(left, bool)
            and not isinstance(right, bool)
        ):
            if op in _FLOAT_BINOPS:
                return _eval_float_binop(op, float(left), float(right))
            return MISSING
        if op == "+" and isinstance(left, str) and isinstance(right, str):
            return left + right
        if op == "+" and isinstance(left, bytes) and isinstance(right, bytes):
            return left + right
        if op == "+" and isinstance(left, list) and isinstance(right, list):
            return left + right
        return _eval_repetition(op, left, right)
    if kind == "compare":
        op = tget(node, "op")
        if op not in _COMPARE_OPS:
            return MISSING
        left = evaluate_in(tget(node, "left"), env)
        right = evaluate_in(tget(node, "right"), env)
        if left is MISSING or right is MISSING:
            return MISSING
        try:
            if op == "==":
                return left == right
            if op == "!=":
                return left != right
            if type(left) is not type(right) and not (
                isinstance(left, (int, float)) and isinstance(right, (int, float))
            ):
                return MISSING
            if op == "<":
                return left < right
            if op == "<=":
                return left <= right
            if op == ">":
                return left > right
            if op == ">=":
                return left >= right
        except TypeError:
            return MISSING
    return MISSING


def _mentions_token(value: Any, depth: int = 0) -> bool:
    """Whether a token hides anywhere inside a compile-time value — the
    str() guard, since the host repr of a token is not a runtime spelling."""

    if depth > 16:
        return True
    if isinstance(value, (ClassToken, InstanceToken)):
        return True
    if isinstance(value, (list, tuple)):
        return any(_mentions_token(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return any(_mentions_token(k, depth + 1) or _mentions_token(v, depth + 1) for k, v in value.items())
    return False


def _eval_call(node: Any, env: ExecEnv) -> Any:
    callee = tget(node, "callee", {})
    args = []
    for arg in tget(node, "args", []):
        value = evaluate_in(arg, env)
        if value is MISSING:
            return MISSING
        args.append(value)
    builtin_call = tget(callee, "kind") == "module" and tget(callee, "module") == "builtins"
    plain_builtin = tget(callee, "kind") == "builtin"
    if builtin_call or plain_builtin:
        name = tget(callee, "name", "")
        # Container mutation rides the call shape in the lowered IR:
        # `xs.append(v)` is a builtins call whose first argument is the
        # receiver. The mutation is the point — the answer is None.
        if name == "list.append" and len(args) == 2 and isinstance(args[0], list):
            args[0].append(args[1])
            return None
        if name == "list.pop" and len(args) == 1 and isinstance(args[0], list):
            try:
                return args[0].pop()
            except IndexError:
                return MISSING
        if name == "len" and len(args) == 1 and isinstance(args[0], (str, bytes, list, tuple, dict)):
            return len(args[0])
        if name == "str" and len(args) == 1 and not _mentions_token(args[0]):
            return str(args[0])
        if name == "int" and len(args) == 1 and isinstance(args[0], (int, bool)):
            return int(args[0])
        if name.startswith("global_get") and len(args) == 1 and isinstance(args[0], str):
            # The answer aliases the module object — mutations through the
            # reference land in the shared table, which is the point of the
            # registration patterns this layer exists for.
            return env.globals.get(args[0], MISSING)
        return MISSING
    if tget(callee, "kind") == "class":
        # Construction of a compile-time-visible instance: the token plus
        # the `__init__` invocation when the class table carries one. The
        # methods reach the frame through the functions table under their
        # cls.Class.method spelling, the same mangling the lowering emits.
        cls_name = tget(callee, "name", "")
        instance = InstanceToken(cls_name)
        init = f"cls.{cls_name}.__init__"
        if init in env.functions:
            result = _invoke(init, [instance] + args, env)
            if result is MISSING and _init_present(env.functions, init):
                # An __init__ that refuses execution abandons the whole
                # construction: the object state would be partial.
                return MISSING
        elif args:
            # Constructor arguments without an evaluatable __init__ have
            # no honest compile-time meaning.
            return MISSING
        return instance
    if tget(callee, "kind") == "function":
        return _invoke(tget(callee, "name"), args, env)
    return MISSING


def _init_present(functions: Any, name: str) -> bool:
    """Whether the functions table carries this initializer body — the
    refusal distinction: absent means the class spells no __init__ (the
    construction is pure allocation), present means it exists and its own
    execution decides."""

    return name in functions


def _invoke(name: str, args: list[Any], env: ExecEnv) -> Any:
    spec = env.functions.get(name)
    if spec is None or env.depth >= EXEC_DEPTH:
        return MISSING
    params, body = spec
    if len(args) != len(params):
        return MISSING
    frame = ExecEnv(env.functions, env.budget, env.depth + 1, env.globals)
    for param, value in zip(params, args, strict=True):
        tset(frame.store, param, value)
    try:
        execute_body(body, frame)
    except _Return as ret:
        return ret.value
    return None


def execute_body(nodes: Any, env: ExecEnv) -> str:
    """Execute a dict-IR statement list in the frame.

    Returns "fallthrough" when the body runs off its end; a return raises
    _Return with the value. Any statement or expression outside the
    executed set — or any budget exhausted — raises nothing and answers
    nothing: the whole execution is abandoned by the caller catching
    ExecRefuse. Fence-on-unknown is total, so a consumer never executes a
    program halfway and keeps the answer.
    """

    for node in nodes or []:
        if not env.spend():
            raise ExecRefuse("fuel exhausted")
        kind = _node_kind(node)
        if kind == "assign":
            target = tget(node, "target")
            if not isinstance(target, str):
                raise ExecRefuse("non-name assign target")
            value = evaluate_in(tget(node, "value"), env)
            if value is MISSING:
                raise ExecRefuse("assign value not evaluatable")
            tset(env.store, target, value)
            continue
        if kind == "setattr":
            owner = evaluate_in(tget(node, "object"), env)
            value = evaluate_in(tget(node, "value"), env)
            if owner is MISSING or value is MISSING:
                raise ExecRefuse("setattr not evaluatable")
            if not isinstance(owner, InstanceToken):
                raise ExecRefuse("setattr on a non-instance")
            owner.fields[tget(node, "name", "")] = value
            continue
        if kind == "setitem":
            container = evaluate_in(tget(node, "container"), env)
            index = evaluate_in(tget(node, "index"), env)
            value = evaluate_in(tget(node, "value"), env)
            if container is MISSING or index is MISSING or value is MISSING:
                raise ExecRefuse("setitem not evaluatable")
            try:
                tset(container, index, value)
            except (IndexError, TypeError, KeyError):
                raise ExecRefuse("setitem raises at runtime") from None
            continue
        if kind == "expr":
            value = evaluate_in(tget(node, "expr"), env)
            if value is MISSING:
                raise ExecRefuse("expr not evaluatable")
            continue
        if kind == "if":
            cond = evaluate_in(tget(node, "cond"), env)
            if cond is MISSING:
                raise ExecRefuse("if condition not evaluatable")
            branch = tget(node, "then") if _truthy(cond) else tget(node, "else")
            execute_body(branch, env)
            continue
        if kind == "while":
            while True:
                if not env.spend():
                    raise ExecRefuse("loop fuel exhausted")
                cond = evaluate_in(tget(node, "cond"), env)
                if cond is MISSING:
                    raise ExecRefuse("while condition not evaluatable")
                if not _truthy(cond):
                    break
                execute_body(tget(node, "body"), env)
            continue
        if kind == "return":
            value = evaluate_in(tget(node, "value"), env)
            if value is MISSING:
                raise ExecRefuse("return value not evaluatable")
            raise _Return(value)
        if kind == "pass":
            continue
        raise ExecRefuse(f"statement kind {kind} not executed")
    return "fallthrough"


class ExecRefuse(Exception):
    pass


def execute_function(name: str, args: list[Any], functions: Any, globals_table: dict[str, Any] | None = None) -> Any:
    """The public shape: invoke a pure user function at compile time.

    `functions` maps names to (params, body) pairs in the dict IR. The
    answer is the function's return value, or MISSING when anything in
    the execution refuses — unknown nodes, runtime-error shapes, budget
    exhaustion — which the consumer reads as its ordinary fence.

    `globals_table` is the compile-time module object: global_get reads
    resolve through it, and since containers answer by reference the
    caller observes the execution's registration effects in the same
    table afterwards.
    """

    env = ExecEnv(functions, globals_table=globals_table)
    try:
        return _invoke(name, args, env)
    except ExecRefuse:
        return MISSING
