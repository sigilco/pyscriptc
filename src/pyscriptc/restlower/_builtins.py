"""Scalar and introspection builtins."""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc._rows_math import ROW_BINDABLE as MATH_ROW_BINDABLE
from pyscriptc.lower._core import _assign, _compare, _const_bool, _name
from pyscriptc.reflection import getattr_note, type_read_note, type_synthesis_note
from pyscriptc.reprspec import elementwise_repr_ast, elementwise_reprable
from pyscriptc.restlower._folds import _STATIC_MISSING, _static_builtin_fold, _static_scalar
from pyscriptc.restlower._shared import (
    _binary,
    _const_int,
    _const_text,
    _field,
    _flag,
    _if_stmt,
    _node_id,
    _node_type,
    _node_type_kind,
    _node_value,
    _pin,
    _span_to,
    _t_leaf,
    _type_kind,
    _type_name,
    _type_value,
)
from pyscriptc.stdlib_queue import MATH_CONSTANTS, SPECIAL_FUNCTIONS, module_status, wave_function
from pyscriptc.stdmore import class_constant, member_callable, module_constant
from pyscriptc.tacc import tacc, tget, thas, tset

# The arms of the dynamic value sum (issue #1226), by the runtime tag code
# the cell carries. The tag codes are the PS_DYN_* enum in the runtime
# header; `bool` is its own arm and `int` also matches it, because
# CPython's bool is a subclass of int.
_DYN_ARMS = {
    "int": 2,
    "bool": 1,
    "float": 3,
    "str": 4,
    "list": 5,
    "dict": 6,
}


def _isinstance(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "isinstance expects 2 argument(s)")
    obj = lo._expr(node.args[0])
    if isinstance(node.args[1], ast.Tuple):
        # `isinstance(x, (A, B))` is the or-chain of the per-type tests,
        # short-circuiting exactly like CPython. The object pins once into
        # a prelude local so its evaluation never repeats, and the chain
        # itself re-lowers as an ordinary `or` over synthesized isinstance
        # calls - each with a single type argument, so a nested tuple
        # recurses through this same expansion and every element resolves
        # through the same machinery the single-type spelling uses. The
        # empty tuple is False, like CPython.
        elts = list(node.args[1].elts)
        if not elts:
            return _const_bool(False, span)
        if isinstance(node.args[0], ast.Name):
            obj_source = node.args[0]
        else:
            pinned = _pin(lo, obj, span, "ii")
            obj_source = ast.copy_location(ast.Name(id=_node_id(pinned), ctx=ast.Load()), node.args[0])
            ast.fix_missing_locations(obj_source)

        def one(elt: ast.expr) -> ast.Call:
            tree = ast.copy_location(
                ast.Call(func=node.func, args=[obj_source, elt], keywords=[]),
                node,
            )
            ast.fix_missing_locations(tree)
            return tree

        chain = ast.copy_location(
            ast.BoolOp(op=ast.Or(), values=[one(elt) for elt in elts]),
            node,
        )
        ast.fix_missing_locations(chain)
        return lo._expr(chain)
    want = lo._isinstance_type(node.args[1])
    return _isinstance_want(lo, node, obj, want, span)


def _class_descendants(lo: Any, name: str) -> list[str]:
    """The closed-world concrete classes that can answer `isinstance(..., name)`."""
    out = []
    for class_name, info in lo.classes.items():
        mro = tget(info, "mro") or [class_name]
        if class_name == name or name in mro:
            out.append(class_name)
    return out


def _or_bool(lo: Any, parts: list[dict[str, Any]], span: dict[str, Any]) -> dict[str, Any] | None:
    if not parts:
        return None
    result = lo._temp("typeor")
    tset(lo.locals, result, _t_leaf("bool"))
    lo.prelude.append(_assign(result, parts[0], span))
    for part in parts[1:]:
        current = _name(result, _t_leaf("bool"), span)
        undecided = _compare("==", current, _const_bool(False, span), span)
        lo.prelude.append(_if_stmt(undecided, [_assign(result, part, span)], [], span))
    return _name(result, _t_leaf("bool"), span)


def _and_bool(left: dict[str, Any], right: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    return _binary("&", left, right, _t_leaf("bool"), span)


def _isinstance_want(
    lo: Any, node: ast.Call, obj: dict[str, Any], want: dict[str, Any], span: dict[str, Any]
) -> dict[str, Any]:
    operand = _node_type(obj)
    if _flag(operand, "optional"):
        elem = tacc(operand, "elem")
        if tget(elem, "union"):
            # An optional union composes two proofs at runtime too: the
            # optional tag excludes None, but the payload's own union tag
            # still decides whether isinstance holds. The payload read and
            # every dispatch it needs stay inside the present branch because
            # the empty optional carries no `_val` cell.
            result = lo._temp("optisinst")
            tset(lo.locals, result, _t_leaf("bool"))
            lo.prelude.append(_assign(result, _const_bool(False, span), span))
            payload = _field(obj, "_val", elem, span)
            saved = lo.prelude
            lo.prelude = []
            try:
                inner = _isinstance_want(lo, node, payload, want, span)
            finally:
                inner_pre = lo.prelude
                lo.prelude = saved
            tag = _field(obj, "_tag", _t_leaf("bool"), span)
            lo.prelude.append(_if_stmt(tag, [*inner_pre, _assign(result, inner, span)], [], span))
            return _name(result, _t_leaf("bool"), span)
        # `isinstance(x, T)` on `T | None` is the tag: the value is exactly
        # its element type or it is None.
        if lo._isinstance_holds(elem, want):
            return _field(obj, "_tag", _t_leaf("bool"), span)
        return _const_bool(False, span)
    uinfo = lo.classes.get(tget(operand, "name") or "") if _type_kind(operand) == "class" else None
    if uinfo is not None and tget(uinfo, "union"):
        # Discriminated unions (issue #1677): the type test is the `_tag`
        # against the indices of every arm the target class matches. An arm
        # matches when it is the target or a subclass of it - the same
        # nominal test `_isinstance_holds` answers for plain values. The
        # arms read off the class table because the IR node's embedded type
        # drops the union metadata in the typed-record round-trip.
        if _type_kind(want) != "class":
            lo.fail(node, "PS2001", "isinstance on a union takes a class")
        arms = tget(uinfo, "arms") or []
        matches = [index for index, arm in enumerate(arms) if lo._isinstance_holds(arm, want)]
        partial = [
            (index, arm)
            for index, arm in enumerate(arms)
            if not lo._isinstance_holds(arm, want) and lo._isinstance_holds(want, arm)
        ]
        tag = _field(obj, "_tag", _t_leaf("int"), span)
        tests = [_compare("==", tag, _const_int(index, span), span) for index in matches]
        for _index, arm in partial:
            payload = _field(obj, "_val", arm, span)
            layout_tests = [
                lo._abi_call("builtins", "class.is", [payload], _t_leaf("bool"), f"ps_obj_layout_is:{class_name}", span)
                for class_name in _class_descendants(lo, str(tget(want, "name")))
            ]
            layout_test = _or_bool(lo, layout_tests, span)
            if layout_test is not None:
                tests.append(layout_test)
        result = _or_bool(lo, tests, span)
        if result is None:
            return _const_bool(False, span)
        return result
    if _type_kind(operand) == "union":
        # A mixed/scalar union's tag is the compile-time arm index. The test
        # therefore asks directly whether the cell is one of the arms the
        # isinstance target admits; subclass overlap can legitimately match
        # more than one arm (`bool` against `int` being the builtin case).
        arms = tget(operand, "arms") or []
        matches = [index for index, arm in enumerate(arms) if lo._isinstance_holds(arm, want)]
        partial = [
            index
            for index, arm in enumerate(arms)
            if not lo._isinstance_holds(arm, want) and lo._isinstance_holds(want, arm)
        ]
        tests = [
            lo._abi_call("builtins", "union.is", [obj, _const_int(index, span)], _t_leaf("bool"), "ps_union_is", span)
            for index in matches
        ]
        for _index in partial:
            if tget(want, "kind") == "bool":
                tests.append(
                    lo._abi_call(
                        "builtins",
                        "union.scalar.is",
                        [obj, _const_int(3, span)],
                        _t_leaf("bool"),
                        "ps_union_scalar_is",
                        span,
                    )
                )
                continue
            layout_tests = [
                lo._abi_call(
                    "builtins",
                    "union.class.is",
                    [obj],
                    _t_leaf("bool"),
                    f"ps_union_obj_layout_is:{class_name}",
                    span,
                )
                for class_name in _class_descendants(lo, str(tget(want, "name")))
            ]
            layout_test = _or_bool(lo, layout_tests, span)
            if layout_test is not None:
                tests.append(layout_test)
        result = _or_bool(lo, tests, span)
        if result is None:
            return _const_bool(False, span)
        return result
    if _type_kind(operand) == "dynval":
        # Issue #1226: the type test on a dynamic value is the runtime tag.
        # The arm names are the lowered scalars and the two heap containers;
        # a user class is not an arm of the sum, so it keeps its fence.
        arm = _DYN_ARMS.get(_type_kind(want))
        if arm is None:
            lo.fail(node, "PS2001", "isinstance on a dynamic value is one of int, float, bool, str, list, dict")
        if _type_name(want) == "list" and tget(want, "elem") is not None:
            lo.fail(node, "PS2001", "isinstance on a dynamic value takes the bare list, not list[T]")
        return lo._abi_call("builtins", "dyn.is", [obj], _t_leaf("bool"), f"ps_dyn_is:{arm}", span)
    if _type_kind(operand) == "exc":
        # `isinstance(e, Exc)` on a caught exception: the runtime parent chain
        # decides, because the caught value carries a code, not a static type.
        if _type_kind(want) != "class":
            lo.fail(node, "PS2001", "isinstance type is not in the lowered subset")
        name = _type_name(want)
        code = lo._exception_code_of(name)
        if code is None:
            # A class that is not an exception: no exception instance matches it.
            return _const_bool(False, span)
        return lo._abi_call("builtins", "exc.isa", [obj], _t_leaf("bool"), f"ps_exc_isa_value:{code}", span)
    flag = lo._isinstance_holds(operand, want)
    return _const_bool(flag, span)


def _getattr(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) not in (2, 3):
        lo.fail(node, "PS2003", "getattr expects 2 or 3 argument(s)")
    obj = lo._expr(node.args[0])
    name = _literal_name(lo, node)
    if len(node.args) == 2:
        return lo._lookup_attr(obj, name, span, node)
    # The three-argument form resolves statically, mirroring the position
    # the probe fold already takes for hasattr: a compiled object's shape
    # is fixed, so the attribute either exists at compile time or it never
    # does. A present attribute answers the ordinary read and the default
    # is dead code; an absent one answers the default's own expression,
    # typed as the default. A class carrying a `__getattr__` hook is the
    # one genuinely dynamic shape - the hook answers names the table does
    # not know, and whether it raises AttributeError for this one is a
    # runtime fact - so that shape keeps refusing rather than guess.
    if lo._has_attr(obj, name):
        return lo._lookup_attr(obj, name, span, node)
    if _type_kind(_node_type(obj)) == "class":
        info = lo.classes.get(_type_name(_node_type(obj)))
        if info is not None and thas(tget(info, "method_kind", {}), "__getattr__"):
            lo.fail(
                node,
                "PS2003",
                "getattr with a default on a class defining __getattr__ is not lowered;"
                " the hook's raise is a runtime fact",
            )
    return lo._expr(node.args[2])


def _hasattr(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "hasattr expects 2 argument(s)")
    name = _literal_name(lo, node)
    # A module probe folds statically (issue #1862): a static binary's
    # surface cannot change at runtime, so the compile-time answer is the
    # answer the program would compute. The fold fires only where the
    # surface is table-closed — a bare `import x` binding of a lowered
    # module or an FFI manifest module — and the predicate mirrors the
    # attribute-resolution chain exactly: a member exists when the chain
    # recognizes it as a constant, a function, a class or a handle, in
    # whichever table the module resolves through.
    probed = _module_surface_probe(lo, node.args[0], name)
    if probed is not None:
        return _const_bool(probed, span)
    obj = lo._expr(node.args[0])
    return _const_bool(lo._has_attr(obj, name), span)


def _module_surface_probe(lo: Any, target: ast.expr, member: str) -> bool | None:
    """Whether `member` exists on the compiled surface of a module reference.

    None when the target is not a table-closed module reference — dotted
    chains, package roots, island modules — and the caller keeps the
    instance path.
    """
    if not isinstance(target, ast.Name):
        return None
    binding = lo.bindings.get(target.id)
    if binding is None or binding.kind != "module":
        return None
    module = binding.module
    if module_status(module) != "lowered":
        return None
    manifest = lo._ffi_module(module)
    if manifest is not None:
        return bool(manifest.const(member) or manifest.handle(member) or manifest.function(member))
    if module == "math" and (member in MATH_CONSTANTS or member in MATH_ROW_BINDABLE):
        return True
    if module_constant(module, member) is not None:
        return True
    if module == "sys" and member == "argv":
        return True
    if class_constant(module, member) is not None:
        return True
    if wave_function(module, member) is not None:
        return True
    if thas(SPECIAL_FUNCTIONS.get(module, frozenset()), member):
        return True
    if member_callable(module, member):
        return True
    return False


def _literal_name(lo: Any, node: ast.Call) -> str:
    arg = node.args[1]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.isidentifier():
        return arg.value
    builtin = node.func.id if isinstance(node.func, ast.Name) else "getattr"
    lo.fail(node, "PS2001", getattr_note(builtin))
    raise AssertionError("unreachable")


def _abs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "abs expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    folded = _static_builtin_fold("abs", arg, span, fence=lo)
    if folded is not None:
        return folded
    kind = _node_type_kind(arg)
    if kind == "int":
        return lo._abi_call("builtins", "abs", [arg], _t_leaf("int"), "ps_abs_i64", span)
    if kind == "float":
        return lo._abi_call("builtins", "abs", [arg], _t_leaf("float"), "ps_abs_f64", span)
    lo.fail(node, "PS2003", "abs is lowered for int and float")
    raise AssertionError("unreachable")


def _divmod(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """divmod(a, b) is the `(a // b, a % b)` pair as a synthetic tuple_2.

    Each operand pins once because it appears in both halves; the halves ride
    the existing `//` and `%` lowering, so int, float, and mixed pairs all
    work, and bool or text operands keep their binop fences.
    """

    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "divmod expects 2 argument(s)")
    pinned = [_pin(lo, lo._expr(arg), span, "dv") for arg in node.args]
    left = ast.Name(id=_node_id(pinned[0]), ctx=ast.Load())
    right = ast.Name(id=_node_id(pinned[1]), ctx=ast.Load())
    elems = []
    for op in (ast.FloorDiv(), ast.Mod()):
        elems.append(lo._expr(_span_to(node, ast.BinOp(left=left, op=op, right=right))))
    return lo._materialize_tuple(elems, span)


_BASE_SYMS = {"hex": "ps_hex_i64", "oct": "ps_oct_i64", "bin": "ps_bin_i64"}


def _base_repr(lo: Any, node: ast.Call, span: dict[str, Any], name: str) -> dict[str, Any]:
    """hex/oct/bin of an int: CPython's `0x`/`0o`/`0b` spellings, sign first."""

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", f"{name} expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    if _node_type_kind(arg) != "int":
        lo.fail(node, "PS1003", f"{name} argument is int")
    return lo._abi_call("builtins", name, [arg], _t_leaf("str"), _BASE_SYMS[name], span)


def _pow_call(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """pow(x, y) is `x ** y`; pow(x, y, m) is `x ** y % m` for ints.

    A negative exponent with a modulus keeps the `**` ValueError instead of
    computing CPython's modular inverse.
    """

    lo._reject_keywords(node)
    if len(node.args) not in {2, 3}:
        lo.fail(node, "PS2003", "pow expects 2 or 3 argument(s)")
    base = lo._pow(node, lo._expr(node.args[0]), lo._expr(node.args[1]), span)
    if len(node.args) == 2:
        return base
    mod = lo._expr(node.args[2])
    if _node_type_kind(base) != "int" or _node_type_kind(mod) != "int":
        lo.fail(node, "PS2003", "pow with a modulus takes int arguments")
    return _binary("%", base, mod, _t_leaf("int"), span)


def _type_call(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """type(e) on a caught exception: the runtime class name as a str carrier.

    CPython returns the class object; the surface this subset needs is
    `type(e).__name__`, so `__name__` on this carrier is the carrier itself
    (see `_lookup_attr`). Any other use of the carrier is not a str.
    """

    lo._reject_keywords(node)
    if len(node.args) != 1:
        if len(node.args) == 3:
            lo.fail(node, "PS2003", type_synthesis_note())
        lo.fail(node, "PS2003", "type expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    if _node_type_kind(arg) != "exc":
        lo.fail(node, "PS2002", type_read_note())
    expr = lo._abi_call("builtins", "exc.name", [arg], _t_leaf("str"), "ps_exc_class", span)
    tset(expr, "attrtype", "type")
    return expr


def _repr(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """repr(x) is `'%r' % x` — the format engine already owns the spellings."""

    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "repr expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    folded = _static_builtin_fold("repr", arg, span, fence=lo)
    if folded is not None:
        return folded
    kind = _node_type_kind(arg)
    if kind == "union":
        return lo._union_repr(arg, node, span)
    style = "percent"
    if kind == "exc":
        return lo._abi_call("builtins", "exc.repr", [arg], _t_leaf("str"), "ps_exc_repr", span)
    if kind == "list":
        if tget(_node_type(arg), "set"):
            lo.fail(node, "PS2002", "repr of a set is not lowered")
        elem_kind = _type_kind(tacc(_node_type(arg), "elem"))
        if elem_kind in {"class", "list"} and elementwise_reprable(tacc(_node_type(arg), "elem"), lo.classes):
            # A list of models reprs as the elementwise repr join
            # (issue #1895): `[` + the elements' own reprs joined on
            # ", " + `]`, which is exactly CPython's list repr. A nested
            # list element recurses through the same rewrite one level
            # down, and the types are finite depth, so the lowering
            # terminates. The spelling
            # is a comprehension over the original iterable expression -
            # evaluated once, in place - and `repr` of each element
            # dispatches to the model's own dunder.
            return lo._expr(elementwise_repr_ast(node.args[0]))
        if elem_kind not in {"int", "float", "str", "bytes"}:
            lo.fail(node, "PS2002", "repr needs scalar list elements")
        fmt = _const_text("%r", "str", span)
        expr = lo._abi_call("builtins", "format", [fmt, arg], _t_leaf("str"), "ps_str_format", span)
        tset(expr, "format_style", "percent")
        return expr
    if kind == "dict":
        value_kinds = {"int", "float", "str", "bytes"}
        dtype = _node_type(arg)
        if _type_kind(tacc(dtype, "key")) not in {"int", "str"} or _type_kind(_type_value(dtype)) not in value_kinds:
            lo.fail(node, "PS2002", "repr needs scalar dict keys and values")
        style = "map"
    elif kind == "class":
        called = lo._dunder_call(node, arg, "__repr__", [], span)
        if called is not None:
            return called
        lo.fail(node, "PS2004", f"repr of {kind} is not lowered")
    elif kind not in {"int", "float", "str", "bool", "bytes"}:
        lo.fail(node, "PS2004", f"repr of {kind} is not lowered")
    fmt = _const_text("%r", "str", span)
    expr = lo._abi_call("builtins", "format", [fmt, arg], _t_leaf("str"), "ps_str_format", span)
    tset(expr, "format_style", style)
    return expr


def _ord(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "ord expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    folded = _static_builtin_fold("ord", arg, span, fence=lo)
    if folded is not None:
        return folded
    if _node_type_kind(arg) != "str":
        lo.fail(node, "PS1003", "ord argument is str")
    return lo._abi_call("builtins", "ord", [arg], _t_leaf("int"), "ps_ord", span)


def _chr(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "chr expects 1 argument(s)")
    arg = lo._expr(node.args[0])
    folded = _static_builtin_fold("chr", arg, span, fence=lo)
    if folded is not None:
        return folded
    val = _static_scalar(arg)
    if val is not _STATIC_MISSING and isinstance(val, int) and not isinstance(val, bool):
        if val < 0 or val > 0x10FFFF:
            lo.fail(node, "PS2003", "chr() arg not in range(0x110000)")
    if _node_type_kind(arg) != "int":
        lo.fail(node, "PS1003", "chr argument is int")
    return lo._abi_call("builtins", "chr", [arg], _t_leaf("str"), "ps_chr", span)


def _round(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    names = ["number", "ndigits"]
    slots: list[ast.expr | None] = [None, None]
    if len(node.args) > 2:
        lo.fail(node, "PS2003", "round expects 1 or 2 argument(s)")
    for index, arg in enumerate(node.args):
        tset(slots, index, arg)
    for keyword in node.keywords:
        if keyword.arg is None:
            lo.fail(node, "PS2002", "round **kwargs are not lowered")
        if keyword.arg not in names:
            lo.fail(node, "PS2003", f"round has no keyword '{keyword.arg}'")
        pos = names.index(str(keyword.arg))
        if slots[pos] is not None:
            lo.fail(node, "PS2003", f"round got multiple values for argument '{keyword.arg}'")
        tset(slots, pos, keyword.value)
    if slots[0] is None:
        lo.fail(node, "PS2003", "round expects a number argument")
    values: list[dict[str, Any] | None] = [None, None]
    raw_digits: dict[str, Any] | None = None
    for index, arg in enumerate(node.args):
        # Pin each argument as it is spelled: a consumed None ndigits still
        # runs after the number expression, exactly as CPython evaluates it.
        raw = lo._expr(arg)
        if index == 1:
            raw_digits = raw
        tset(values, index, _pin(lo, raw, span, f"rnd{index}"))
    for keyword in node.keywords:
        pos = names.index(str(keyword.arg))
        raw = lo._expr(keyword.value)
        if pos == 1:
            raw_digits = raw
        tset(values, pos, _pin(lo, raw, span, f"rnd{pos}"))

    arg = values[0]
    digits = values[1]
    if arg is None:
        raise AssertionError("round number slot checked above")
    omitted = digits is None or _node_type_kind(digits) == "none"
    if omitted:
        if _node_type_kind(arg) == "int":
            return arg
        if _node_type_kind(arg) != "float":
            lo.fail(node, "PS1003", "round argument is float")
        return lo._abi_call("builtins", "round", [arg], _t_leaf("int"), "ps_round_i64", span)
    if digits is None:
        raise AssertionError("round ndigits slot is present")
    if _node_type_kind(arg) != "float":
        lo.fail(node, "PS1003", "round argument is float")
    if _node_type_kind(digits) != "int":
        lo.fail(node, "PS1003", "round ndigits is int or None")
    folded = _static_builtin_fold("round", raw_digits, span) if raw_digits is not None else None
    if folded is not None:
        nd = _node_value(folded)
        if isinstance(nd, str) and nd.lstrip("-").isdigit():
            nd = int(nd)
        if isinstance(nd, int) and not 0 <= nd <= 8:
            lo.fail(node, "PS2003", "round ndigits must be between 0 and 8; CPython also rounds by -8 <= ndigits < 0")
    return lo._abi_call("builtins", "round", [arg, digits], _t_leaf("float"), "ps_round_nd", span)
