"""GENERATED from lowering/math.toml by scripts/gen_lowering.py - do not edit.

math call lowering: the scalar math calls
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.lower._core import _show
from pyscriptc.restlower._shared import _cast_float
from pyscriptc.tacc import tacc


def _lower_sqrt(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.sqrt expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.sqrt argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "sqrt", [arg0], {"kind": "float"}, "", span)


def _lower_fabs(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.fabs expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.fabs argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "fabs", [arg0], {"kind": "float"}, "", span)


def _lower_sin(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.sin expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.sin argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "sin", [arg0], {"kind": "float"}, "", span)


def _lower_cos(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.cos expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.cos argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "cos", [arg0], {"kind": "float"}, "", span)


def _lower_tan(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.tan expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.tan argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "tan", [arg0], {"kind": "float"}, "", span)


def _lower_exp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.exp expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.exp argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "exp", [arg0], {"kind": "float"}, "", span)


def _lower_log(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.log expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.log argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "log", [arg0], {"kind": "float"}, "", span)


def _lower_log2(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.log2 expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.log2 argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "log2", [arg0], {"kind": "float"}, "", span)


def _lower_log10(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.log10 expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.log10 argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "log10", [arg0], {"kind": "float"}, "", span)


def _lower_hypot(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.hypot expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.hypot argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.hypot argument is {_show(tacc(arg1, 'type'))}, expected float")
    return lo._abi_call("math", "hypot", [arg0, arg1], {"kind": "float"}, "", span)


def _lower_pow(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.pow expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.pow argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.pow argument is {_show(tacc(arg1, 'type'))}, expected float")
    return lo._abi_call("math", "pow", [arg0, arg1], {"kind": "float"}, "", span)


def _lower_atan2(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.atan2 expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.atan2 argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.atan2 argument is {_show(tacc(arg1, 'type'))}, expected float")
    return lo._abi_call("math", "atan2", [arg0, arg1], {"kind": "float"}, "", span)


def _lower_floor(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.floor expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        return arg0
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.floor argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "floor", [arg0], {"kind": "int"}, "", span)


def _lower_ceil(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.ceil expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        return arg0
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.ceil argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "ceil", [arg0], {"kind": "int"}, "", span)


def _lower_trunc(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.trunc expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        return arg0
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.trunc argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "trunc", [arg0], {"kind": "int"}, "", span)


def _lower_isnan(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.isnan expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.isnan argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "isnan", [arg0], {"kind": "bool"}, "", span)


def _lower_isinf(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.isinf expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.isinf argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "isinf", [arg0], {"kind": "bool"}, "", span)


def _lower_isfinite(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.isfinite expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.isfinite argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "isfinite", [arg0], {"kind": "bool"}, "", span)


def _lower_asin(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.asin expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.asin argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "asin", [arg0], {"kind": "float"}, "", span)


def _lower_acos(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.acos expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.acos argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "acos", [arg0], {"kind": "float"}, "", span)


def _lower_atan(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.atan expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.atan argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "atan", [arg0], {"kind": "float"}, "", span)


def _lower_sinh(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.sinh expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.sinh argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "sinh", [arg0], {"kind": "float"}, "", span)


def _lower_cosh(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.cosh expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.cosh argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "cosh", [arg0], {"kind": "float"}, "", span)


def _lower_tanh(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.tanh expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.tanh argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "tanh", [arg0], {"kind": "float"}, "", span)


def _lower_asinh(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.asinh expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.asinh argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "asinh", [arg0], {"kind": "float"}, "", span)


def _lower_acosh(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.acosh expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.acosh argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "acosh", [arg0], {"kind": "float"}, "", span)


def _lower_atanh(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.atanh expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.atanh argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "atanh", [arg0], {"kind": "float"}, "", span)


def _lower_degrees(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.degrees expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.degrees argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "degrees", [arg0], {"kind": "float"}, "", span)


def _lower_radians(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.radians expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.radians argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "radians", [arg0], {"kind": "float"}, "", span)


def _lower_fmod(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.fmod expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.fmod argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.fmod argument is {_show(tacc(arg1, 'type'))}, expected float")
    return lo._abi_call("math", "fmod", [arg0, arg1], {"kind": "float"}, "", span)


def _lower_factorial(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.factorial expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.factorial argument is {_show(tacc(arg0, 'type'))}, expected int")
    return lo._abi_call("math", "factorial", [arg0], {"kind": "int"}, "ps_math_factorial", span)


def _lower_lcm(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.lcm expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.lcm argument is {_show(tacc(arg0, 'type'))}, expected int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.lcm argument is {_show(tacc(arg1, 'type'))}, expected int")
    return lo._abi_call("math", "lcm", [arg0, arg1], {"kind": "int"}, "ps_math_lcm", span)


def _lower_ulp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.ulp expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.ulp argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "ulp", [arg0], {"kind": "float"}, "ps_math_ulp", span)


def _lower_nextafter(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.nextafter expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.nextafter argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.nextafter argument is {_show(tacc(arg1, 'type'))}, expected float")
    return lo._abi_call("math", "nextafter", [arg0, arg1], {"kind": "float"}, "ps_math_nextafter", span)


def _lower_modf(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.modf expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.modf argument is {_show(tacc(arg0, 'type'))}, expected float")
    first = lo._abi_call(
        "math",
        "modf.first",
        [arg0],
        {"kind": "float"},
        "ps_math_modf_first",
        span,
    )
    second = lo._abi_call(
        "math",
        "modf.second",
        [arg0],
        {"kind": "float"},
        "ps_math_modf_second",
        span,
    )
    return lo._materialize_tuple([first, second], span, node)


def _lower_frexp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.frexp expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.frexp argument is {_show(tacc(arg0, 'type'))}, expected float")
    first = lo._abi_call(
        "math",
        "frexp.first",
        [arg0],
        {"kind": "float"},
        "ps_math_frexp_first",
        span,
    )
    second = lo._abi_call(
        "math",
        "frexp.second",
        [arg0],
        {"kind": "int"},
        "ps_math_frexp_second",
        span,
    )
    return lo._materialize_tuple([first, second], span, node)


def _lower_ldexp(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.ldexp expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.ldexp argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.ldexp argument is {_show(tacc(arg1, 'type'))}, expected int")
    return lo._abi_call("math", "ldexp", [arg0, arg1], {"kind": "float"}, "ps_math_ldexp", span)


def _lower_expm1(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.expm1 expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.expm1 argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "expm1", [arg0], {"kind": "float"}, "ps_math_expm1", span)


def _lower_log1p(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.log1p expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.log1p argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "log1p", [arg0], {"kind": "float"}, "ps_math_log1p", span)


def _lower_fma(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 3:
        lo.fail(node, "PS2003", "math.fma expects 3 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.fma argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.fma argument is {_show(tacc(arg1, 'type'))}, expected float")
    arg2 = lo._expr(node.args[2])
    if tacc(tacc(arg2, "type"), "kind") == "int":
        arg2 = _cast_float(arg2, span)
    if tacc(tacc(arg2, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.fma argument is {_show(tacc(arg2, 'type'))}, expected float")
    return lo._abi_call("math", "fma", [arg0, arg1, arg2], {"kind": "float"}, "ps_math_fma", span)


def _lower_comb(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.comb expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.comb argument is {_show(tacc(arg0, 'type'))}, expected int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.comb argument is {_show(tacc(arg1, 'type'))}, expected int")
    return lo._abi_call("math", "comb", [arg0, arg1], {"kind": "int"}, "ps_math_comb", span)


def _lower_perm(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.perm expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.perm argument is {_show(tacc(arg0, 'type'))}, expected int")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.perm argument is {_show(tacc(arg1, 'type'))}, expected int")
    return lo._abi_call("math", "perm", [arg0, arg1], {"kind": "int"}, "ps_math_perm", span)


def _lower_isqrt(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.isqrt expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"math.isqrt argument is {_show(tacc(arg0, 'type'))}, expected int")
    return lo._abi_call("math", "isqrt", [arg0], {"kind": "int"}, "ps_math_isqrt", span)


def _lower_copysign(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "math.copysign expects 2 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.copysign argument is {_show(tacc(arg0, 'type'))}, expected float")
    arg1 = lo._expr(node.args[1])
    if tacc(tacc(arg1, "type"), "kind") == "int":
        arg1 = _cast_float(arg1, span)
    if tacc(tacc(arg1, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.copysign argument is {_show(tacc(arg1, 'type'))}, expected float")
    return lo._abi_call("math", "copysign", [arg0, arg1], {"kind": "float"}, "", span)


def _lower_cbrt(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.cbrt expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.cbrt argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "cbrt", [arg0], {"kind": "float"}, "", span)


def _lower_erf(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.erf expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.erf argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "erf", [arg0], {"kind": "float"}, "", span)


def _lower_erfc(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.erfc expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.erfc argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "erfc", [arg0], {"kind": "float"}, "", span)


def _lower_gamma(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.gamma expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.gamma argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "gamma", [arg0], {"kind": "float"}, "", span)


def _lower_lgamma(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    lo._reject_keywords(node)
    if len(node.args) != 1:
        lo.fail(node, "PS2003", "math.lgamma expects 1 argument(s)")
    arg0 = lo._expr(node.args[0])
    if tacc(tacc(arg0, "type"), "kind") == "int":
        arg0 = _cast_float(arg0, span)
    if tacc(tacc(arg0, "type"), "kind") != "float":
        lo.fail(node, "PS1003", f"math.lgamma argument is {_show(tacc(arg0, 'type'))}, expected float")
    return lo._abi_call("math", "lgamma", [arg0], {"kind": "float"}, "", span)


def _math_call(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    if attr == "sqrt":
        return _lower_sqrt(lo, node, span)
    elif attr == "fabs":
        return _lower_fabs(lo, node, span)
    elif attr == "sin":
        return _lower_sin(lo, node, span)
    elif attr == "cos":
        return _lower_cos(lo, node, span)
    elif attr == "tan":
        return _lower_tan(lo, node, span)
    elif attr == "exp":
        return _lower_exp(lo, node, span)
    elif attr == "log":
        return _lower_log(lo, node, span)
    elif attr == "log2":
        return _lower_log2(lo, node, span)
    elif attr == "log10":
        return _lower_log10(lo, node, span)
    elif attr == "hypot":
        return _lower_hypot(lo, node, span)
    elif attr == "pow":
        return _lower_pow(lo, node, span)
    elif attr == "atan2":
        return _lower_atan2(lo, node, span)
    elif attr == "floor":
        return _lower_floor(lo, node, span)
    elif attr == "ceil":
        return _lower_ceil(lo, node, span)
    elif attr == "trunc":
        return _lower_trunc(lo, node, span)
    elif attr == "isnan":
        return _lower_isnan(lo, node, span)
    elif attr == "isinf":
        return _lower_isinf(lo, node, span)
    elif attr == "isfinite":
        return _lower_isfinite(lo, node, span)
    elif attr == "asin":
        return _lower_asin(lo, node, span)
    elif attr == "acos":
        return _lower_acos(lo, node, span)
    elif attr == "atan":
        return _lower_atan(lo, node, span)
    elif attr == "sinh":
        return _lower_sinh(lo, node, span)
    elif attr == "cosh":
        return _lower_cosh(lo, node, span)
    elif attr == "tanh":
        return _lower_tanh(lo, node, span)
    elif attr == "asinh":
        return _lower_asinh(lo, node, span)
    elif attr == "acosh":
        return _lower_acosh(lo, node, span)
    elif attr == "atanh":
        return _lower_atanh(lo, node, span)
    elif attr == "degrees":
        return _lower_degrees(lo, node, span)
    elif attr == "radians":
        return _lower_radians(lo, node, span)
    elif attr == "fmod":
        return _lower_fmod(lo, node, span)
    elif attr == "factorial":
        return _lower_factorial(lo, node, span)
    elif attr == "lcm":
        return _lower_lcm(lo, node, span)
    elif attr == "ulp":
        return _lower_ulp(lo, node, span)
    elif attr == "nextafter":
        return _lower_nextafter(lo, node, span)
    elif attr == "modf":
        return _lower_modf(lo, node, span)
    elif attr == "frexp":
        return _lower_frexp(lo, node, span)
    elif attr == "ldexp":
        return _lower_ldexp(lo, node, span)
    elif attr == "expm1":
        return _lower_expm1(lo, node, span)
    elif attr == "log1p":
        return _lower_log1p(lo, node, span)
    elif attr == "fma":
        return _lower_fma(lo, node, span)
    elif attr == "comb":
        return _lower_comb(lo, node, span)
    elif attr == "perm":
        return _lower_perm(lo, node, span)
    elif attr == "isqrt":
        return _lower_isqrt(lo, node, span)
    elif attr == "copysign":
        return _lower_copysign(lo, node, span)
    elif attr == "cbrt":
        return _lower_cbrt(lo, node, span)
    elif attr == "erf":
        return _lower_erf(lo, node, span)
    elif attr == "erfc":
        return _lower_erfc(lo, node, span)
    elif attr == "gamma":
        return _lower_gamma(lo, node, span)
    elif attr == "lgamma":
        return _lower_lgamma(lo, node, span)
    lo.fail(node, "PS2001", f"math.{attr} is not in the lowered subset of math")
    raise AssertionError("unreachable")
