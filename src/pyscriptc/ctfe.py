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
    if not isinstance(node, dict):
        return ""
    kind = node.get("kind")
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
    typ = node.get("type")
    if not isinstance(typ, dict):
        return MISSING
    kind = typ.get("kind")
    value = node.get("value")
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
        op = node.get("op")
        operand = evaluate(node.get("operand"))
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
        op = node.get("op")
        left = evaluate(node.get("left"))
        right = evaluate(node.get("right"))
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
        op = node.get("op")
        if op not in _COMPARE_OPS:
            return MISSING
        left = evaluate(node.get("left"))
        right = evaluate(node.get("right"))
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
    evaluator owns the algebra. Calls and every other shape answer
    MISSING — the positions keep their existing fences for them.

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
