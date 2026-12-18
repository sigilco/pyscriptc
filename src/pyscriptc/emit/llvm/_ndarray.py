"""The pyscriptc_ndarray emission (issue #496, M1).

An ndarray value is the pointer to the runtime's `PsNd` record. The
lowering hands the emitter the symbol of the runtime call, so this module
only has to render the call and the few reads that are not a plain call:
the shape slot, the scalar reductions and the indexed element reads.

The dtype rides on the IR type's `label` (`ndarray[float64]`), because the
label is the one part of a class type the dict IR round trip keeps: the
`dtype` key of a type dict does not survive it, and a silent loss here
would make a float32 array arithmetic in float64.
"""

from __future__ import annotations

from typing import Any

from pyscriptc.errors import IRError
from pyscriptc.tirserde import dict_to_node
from pyscriptc.tacc import tacc, thas, tget, tisnode, titems

# The dtype codes, the order the runtime's enum spells.
_DTYPE_CODES = {"int32": 0, "int64": 1, "float32": 2, "float64": 3}

# The dtype names, in the code order: the emitter renders the name for
# the `dtype` attribute out of the code the runtime returns.
_DTYPE_NAMES = ["int32", "int64", "float32", "float64"]


def _nd_dtype_of(typ: dict[str, Any]) -> str:
    """The dtype an ndarray IR type carries, read back from its label."""
    return _label_parts(typ)[0]


def _label_parts(typ: dict[str, Any]) -> tuple[str, int]:
    label = str(tget(typ, "label", ""))
    if not (label.startswith("ndarray[") and label.endswith("]")):
        return ("float64", 1)
    body = label[len("ndarray[") : -1]
    parts = body.split(",")
    dtype = parts[0].strip() or "float64"
    ndim = 1
    if len(parts) > 1 and parts[1].strip().isdigit():
        ndim = int(parts[1].strip())
    return (dtype, ndim)


def _nd_dtype_code(typ: dict[str, Any]) -> int:
    return _DTYPE_CODES.get(_nd_dtype_of(typ), 3)


class NdArrayMixin:
    """The ndarray calls, as a mixin over the LLVM emitter."""

    def _nd_emit(self, expr: dict[str, Any], values: list[str]) -> str:
        """The module-level and method calls that are not a plain ABI call."""
        symbol = tget(expr, "symbol", "")
        if symbol == "ps_nd_tobytes":
            return self._nd_tobytes(values)
        if symbol in {"ps_nd_sum", "ps_nd_min", "ps_nd_max", "ps_nd_mean", "ps_nd_std", "ps_nd_var", "ps_nd_prod"}:
            return self._nd_reduce(expr, values, symbol)
        if symbol in {"ps_nd_argmin", "ps_nd_argmax"}:
            return self._nd_argreduce(expr, values, symbol)
        if symbol in {"ps_nd_argmin_axis", "ps_nd_argmax_axis"}:
            # The axis form: the runtime answers the index array, which
            # the lowering named as an ndarray type, so the pointer is the
            # result.
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol == "ps_nd_tolist":
            return self._nd_tolist(expr, values)
        if symbol in {"ps_nd_ndim", "ps_nd_size", "ps_nd_nbytes"}:
            return self._nd_int_attr(symbol, values)
        if symbol == "ps_nd_dtype":
            return self._nd_dtype_attr(values)
        if symbol == "ps_nd_shape":
            return self._nd_shape(values)
        if symbol == "ps_nd_element":
            return self._nd_element(expr, values)
        if symbol == "ps_nd_element_i64":
            return self._nd_element_i64(expr, values)
        if symbol == "ps_nd_getitem":
            return self._nd_getitem(expr, values)
        if symbol == "ps_nd_setitem":
            return self._nd_setitem(expr, values)
        if symbol == "ps_nd_boolean_index":
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_slice":
            return self._nd_plain(symbol, values, ["ptr", "i64", "i64", "i64", "i64", "i64"])
        if symbol == "ps_nd_reshape":
            return self._nd_reshape(expr, values)
        if symbol in {"ps_nd_zeros", "ps_nd_ones", "ps_nd_full"}:
            return self._nd_filled(expr, values, symbol)
        if symbol == "ps_nd_from_seq":
            return self._nd_from_seq(expr, values)
        if symbol == "ps_nd_arange":
            return self._nd_arange(expr, values)
        if symbol == "ps_nd_linspace":
            return self._nd_linspace(expr, values)
        if symbol in {"ps_nd_concatenate", "ps_nd_stack", "ps_nd_matmul"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_where":
            return self._nd_plain(symbol, values, ["ptr", "ptr", "ptr"])
        if symbol in {"ps_nd_sort", "ps_nd_argsort", "ps_nd_cumsum", "ps_nd_cumprod"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol in {"ps_nd_isnan", "ps_nd_isinf", "ps_nd_isfinite"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol in {"ps_nd_all", "ps_nd_any"}:
            # The truth reductions answer an int64 zero or one; the bool
            # scalar of the lowering is the i1 narrowing of it.
            self._abi_decl(symbol, "i64", ["ptr"])
            wide = self._call_ret("i64", symbol, [f"ptr {values[0]}"])
            reg = self.tmp()
            self.line(f"{reg} = trunc i64 {wide} to i1")
            return reg
        if symbol in {"ps_nd_signbit", "ps_nd_reciprocal"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol == "ps_nd_copysign":
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_clip":
            lo = self._to_double(expr, 2, values[2])
            hi = self._to_double(expr, 3, values[3])
            params = ["ptr", "i64", "double", "double"]
            self._abi_decl(symbol, "ptr", params)
            return self._call_ret(
                "ptr",
                symbol,
                [f"ptr {values[0]}", f"i64 {values[1]}", f"double {lo}", f"double {hi}"],
            )
        if symbol == "ps_nd_copy" or symbol == "ps_nd_ravel" or symbol == "ps_nd_transpose":
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol in {
            "ps_nd_sqrt",
            "ps_nd_exp",
            "ps_nd_expm1",
            "ps_nd_log",
            "ps_nd_log2",
            "ps_nd_log10",
            "ps_nd_log1p",
            "ps_nd_sin",
            "ps_nd_cos",
            "ps_nd_tan",
            "ps_nd_abs",
            "ps_nd_sign",
            "ps_nd_floor",
            "ps_nd_ceil",
            "ps_nd_trunc",
            "ps_nd_round",
            "ps_nd_negative",
            "ps_nd_positive",
            "ps_nd_square",
            "ps_nd_asin",
            "ps_nd_acos",
            "ps_nd_atan",
            "ps_nd_sinh",
            "ps_nd_cosh",
            "ps_nd_asinh",
            "ps_nd_acosh",
            "ps_nd_atanh",
            "ps_nd_cbrt",
            "ps_nd_exp2",
        }:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol == "ps_nd_astype":
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol in {"ps_nd_add", "ps_nd_sub", "ps_nd_mul", "ps_nd_div", "ps_nd_floordiv", "ps_nd_mod"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {"ps_nd_maximum", "ps_nd_minimum"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {"ps_nd_pow", "ps_nd_atan2", "ps_nd_hypot"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {"ps_nd_ldexp", "ps_nd_nextafter", "ps_nd_gcd", "ps_nd_lcm"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {"ps_nd_fmod", "ps_nd_fmax", "ps_nd_fmin", "ps_nd_heaviside"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_take":
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_pad":
            slot = self._nd_shape_slot(values[1:], len(values) - 1)
            self._abi_decl(symbol, "ptr", ["ptr", "ptr"])
            return self._call_ret("ptr", symbol, [f"ptr {values[0]}", f"ptr {slot}"])
        if symbol in {"ps_nd_expand_dims", "ps_nd_squeeze_axis"}:
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol == "ps_nd_tile":
            slot = self._nd_shape_slot(values[2:], len(values) - 2)
            self._abi_decl(symbol, "ptr", ["ptr", "i64", "ptr"])
            return self._call_ret("ptr", symbol, [f"ptr {values[0]}", f"i64 {values[1]}", f"ptr {slot}"])
        if symbol in {"ps_nd_vstack", "ps_nd_hstack"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_concat2":
            return self._nd_plain(symbol, values, ["ptr", "ptr", "i64"])
        if symbol == "ps_nd_stack_flat":
            return self._nd_plain(symbol, values, ["ptr", "ptr", "i64", "i64"])
        if symbol == "ps_nd_split_n":
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol == "ps_nd_split_indices":
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {"ps_nd_flatnonzero", "ps_nd_unique"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol == "ps_nd_vdot":
            self._abi_decl(symbol, "ptr", ["ptr", "ptr"])
            arr = self._call_ret("ptr", symbol, [f"ptr {values[0]}", f"ptr {values[1]}"])
            result_type: Any = dict_to_node(expr).type
            if result_type is not None and result_type.kind == "int":
                self._abi_decl("ps_nd_scalar_i64", "i64", ["ptr"])
                return self._call_ret("i64", "ps_nd_scalar_i64", [f"ptr {arr}"])
            self._abi_decl("ps_nd_scalar", "double", ["ptr"])
            return self._call_ret("double", "ps_nd_scalar", [f"ptr {arr}"])
        if symbol == "ps_nd_count_nonzero":
            self._abi_decl(symbol, "i64", ["ptr"])
            return self._call_ret("i64", symbol, [f"ptr {values[0]}"])
        if symbol == "ps_nd_repeat_uniform":
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol == "ps_nd_repeat_counts":
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol == "ps_nd_diag":
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol in {"ps_nd_triu", "ps_nd_tril"}:
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol in {"ps_nd_flip"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol == "ps_nd_roll":
            return self._nd_plain(symbol, values, ["ptr", "i64"])
        if symbol in {"ps_nd_trace", "ps_nd_trace_i64"}:
            ret = "double" if symbol == "ps_nd_trace" else "i64"
            self._abi_decl(symbol, ret, ["ptr", "i64"])
            return self._call_ret(ret, symbol, [f"ptr {values[0]}", f"i64 {values[1]}"])
        if symbol == "ps_nd_eye":
            return self._nd_plain(symbol, values, ["i64", "i64", "i64", "i64"])
        if symbol == "ps_nd_fill1":
            fill = self._to_double(expr, 1, values[1])
            self._abi_decl(symbol, "ptr", ["i64", "double"])
            return self._call_ret("ptr", symbol, [f"i64 {values[0]}", f"double {fill}"])
        if symbol in {
            "ps_nd_logical_and",
            "ps_nd_logical_or",
            "ps_nd_logical_xor",
            "ps_nd_bitwise_and",
            "ps_nd_bitwise_or",
            "ps_nd_bitwise_xor",
            "ps_nd_left_shift",
            "ps_nd_right_shift",
        }:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {"ps_nd_logical_not", "ps_nd_bitwise_not"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol in {"ps_nd_nan_to_num", "ps_nd_deg2rad", "ps_nd_rad2deg"}:
            return self._nd_plain(symbol, values, ["ptr"])
        if symbol in {"ps_nd_eq", "ps_nd_ne", "ps_nd_lt", "ps_nd_le", "ps_nd_gt", "ps_nd_ge"}:
            return self._nd_plain(symbol, values, ["ptr", "ptr"])
        if symbol in {
            "ps_nd_add_s",
            "ps_nd_sub_s",
            "ps_nd_mul_s",
            "ps_nd_div_s",
            "ps_nd_floordiv_s",
            "ps_nd_mod_s",
            "ps_nd_eq_s",
            "ps_nd_ne_s",
            "ps_nd_lt_s",
            "ps_nd_le_s",
            "ps_nd_gt_s",
            "ps_nd_ge_s",
            "ps_nd_pow_s",
        }:
            return self._nd_scalar_op(expr, values, symbol)
        if symbol in {
            "ps_nd_add_f",
            "ps_nd_sub_f",
            "ps_nd_mul_f",
            "ps_nd_div_f",
            "ps_nd_floordiv_f",
            "ps_nd_mod_f",
            "ps_nd_eq_f",
            "ps_nd_ne_f",
            "ps_nd_lt_f",
            "ps_nd_le_f",
            "ps_nd_gt_f",
            "ps_nd_ge_f",
            "ps_nd_pow_f",
        }:
            return self._nd_scalar_op(expr, values, symbol)
        raise IRError(f"no pyscriptc_ndarray emission for {symbol}")

    def _nd_scalar_op(self, expr: dict[str, Any], values: list[str], symbol: str) -> str:
        """The array-with-scalar ops: the scalar rides as a double, so an
        int literal widens before the call."""
        scalar = self._to_double(expr, 1, values[1])
        self._abi_decl(symbol, "ptr", ["ptr", "double"])
        return self._call_ret("ptr", symbol, [f"ptr {values[0]}", f"double {scalar}"])

    def _nd_plain(self, symbol: str, values: list[str], params: list[str]) -> str:
        """A call whose arguments map one to one onto the runtime params."""
        rendered: list[str] = []
        for value, param in zip(values, params, strict=False):
            rendered.append(f"{param} {value}")
        self._abi_decl(symbol, "ptr", params)
        return self._call_ret("ptr", symbol, rendered)

    def _to_double(self, expr: dict[str, Any], index: int, value: str) -> str:
        """One arg as a double: an int arg widens, a float arg passes.

        The argument's type reads through the typed `T` record (#829): the
        kind tag comes off the record, not off a raw `["kind"]` subscript.
        """
        arg: Any = dict_to_node(expr).args[index]
        arg_type: Any = arg.type
        if arg_type is not None and arg_type.kind == "int":
            reg = self.tmp()
            self.line(f"{reg} = sitofp i64 {value} to double")
            return reg
        return value

    def _nd_arange(self, expr: dict[str, Any], values: list[str]) -> str:
        """`arange`: the range bounds ride as doubles, whatever the source
        arguments' own numeric type."""
        start = self._to_double(expr, 1, values[1])
        stop = self._to_double(expr, 2, values[2])
        step = self._to_double(expr, 3, values[3])
        self._abi_decl("ps_nd_arange", "ptr", ["i64", "double", "double", "double"])
        return self._call_ret(
            "ptr", "ps_nd_arange", [f"i64 {values[0]}", f"double {start}", f"double {stop}", f"double {step}"]
        )

    def _nd_linspace(self, expr: dict[str, Any], values: list[str]) -> str:
        """`linspace`: the bounds ride as doubles, the count as an int."""
        start = self._to_double(expr, 1, values[1])
        stop = self._to_double(expr, 2, values[2])
        self._abi_decl("ps_nd_linspace", "ptr", ["i64", "double", "double", "i64"])
        return self._call_ret(
            "ptr", "ps_nd_linspace", [f"i64 {values[0]}", f"double {start}", f"double {stop}", f"i64 {values[3]}"]
        )

    def _nd_shape_slot(self, values: list[str], ndim: int) -> str:
        """The shape extents as a stack slot the runtime reads."""
        slot = self._alloca(f"[{max(ndim, 1)} x i64]")
        for index in range(ndim):
            base = self.tmp()
            self.line(f"{base} = getelementptr [{max(ndim, 1)} x i64], ptr {slot}, i64 0, i64 {index}")
            self.line(f"store i64 {values[index]}, ptr {base}")
        return slot

    def _nd_filled(self, expr: dict[str, Any], values: list[str], symbol: str) -> str:
        """`zeros`, `ones` and `full`: the shape rides as a stack slot the
        runtime reads through a pointer, after the dtype and the ndim.

        The ndim is the arg count: the dtype, the ndim, then one arg per
        extent (`full` adds the fill value at the end). The lowering spells
        the same shape, so the count is the contract.
        """
        ndim = len(values) - 2
        if symbol == "ps_nd_full":
            ndim -= 1
        slot = self._nd_shape_slot(values[2:], ndim)
        params = ["i64", "i64", "ptr"]
        rendered = [f"i64 {values[0]}", f"i64 {values[1]}", f"ptr {slot}"]
        if symbol == "ps_nd_full":
            params.append("double")
            fill = self._to_double(expr, len(values) - 1, values[-1])
            rendered.append(f"double {fill}")
        self._abi_decl(symbol, "ptr", params)
        return self._call_ret("ptr", symbol, rendered)

    def _nd_reshape(self, expr: dict[str, Any], values: list[str]) -> str:
        """`reshape`: the new shape rides as a stack slot. The arg count is
        the array, the ndim, then one arg per extent."""
        ndim = len(values) - 2
        slot = self._nd_shape_slot(values[2:], ndim)
        self._abi_decl("ps_nd_reshape", "ptr", ["ptr", "i64", "ptr"])
        return self._call_ret("ptr", "ps_nd_reshape", [f"ptr {values[0]}", f"i64 {values[1]}", f"ptr {slot}"])

    def _nd_from_seq(self, expr: dict[str, Any], values: list[str]) -> str:
        """`array(dtype, data)`: the data is a list, so the runtime reads it
        as a PsSeq."""
        self._abi_decl("ps_nd_from_seq", "ptr", ["i64", "ptr", "i64"])
        return self._call_ret("ptr", "ps_nd_from_seq", [f"i64 {values[0]}", f"ptr {values[1]}", f"i64 {values[2]}"])

    def _nd_tobytes(self, values: list[str]) -> str:
        """`tobytes()`: the raw buffer out through the buf ABI."""
        self._abi_decl("ps_nd_tobytes", "void", ["ptr", "ptr"])
        return self._buf_out("ps_nd_tobytes", [f"ptr {values[0]}"])

    def _nd_int_attr(self, symbol: str, values: list[str]) -> str:
        """`ndim`, `size` and `nbytes`: an int out of the record."""
        self._abi_decl(symbol, "i64", ["ptr"])
        return self._call_ret("i64", symbol, [f"ptr {values[0]}"])

    def _nd_dtype_attr(self, values: list[str]) -> str:
        """`dtype`: the dtype code, which the emitter turns into the name."""
        self._abi_decl("ps_nd_dtype", "i64", ["ptr"])
        return self._call_ret("i64", "ps_nd_dtype", [f"ptr {values[0]}"])

    def _nd_shape(self, values: list[str]) -> str:
        """`shape`: the extents as a list of ints."""
        self._abi_decl("ps_nd_shape", "ptr", ["ptr"])
        return self._call_ret("ptr", "ps_nd_shape", [f"ptr {values[0]}"])

    def _nd_reduce(self, expr: dict[str, Any], values: list[str], symbol: str) -> str:
        """The reductions: the runtime returns the reduced array, and the
        emitter reads the number out of it. A whole-array reduction is a
        zero-dimensional array, so the value is the single element.

        The result type the lowering named decides the read: a scalar type
        (the whole-array reduction) reads the single element out of the
        zero-dimensional array, an ndarray type (the axis reduction) passes
        the array through."""
        self._abi_decl(symbol, "ptr", ["ptr", "i64", "i64"])
        arr = self._call_ret("ptr", symbol, [f"ptr {values[0]}", f"i64 {values[1]}", f"i64 {values[2]}"])
        # The result type reads through the typed `T` record (#829).
        result_type: Any = dict_to_node(expr).type
        result_kind: str = result_type.kind if result_type is not None else "any"
        if result_kind == "class":
            return arr
        if result_kind == "int":
            self._abi_decl("ps_nd_scalar_i64", "i64", ["ptr"])
            return self._call_ret("i64", "ps_nd_scalar_i64", [f"ptr {arr}"])
        self._abi_decl("ps_nd_scalar", "double", ["ptr"])
        return self._call_ret("double", "ps_nd_scalar", [f"ptr {arr}"])

    def _nd_argreduce(self, expr: dict[str, Any], values: list[str], symbol: str) -> str:
        """`argmin` and `argmax`: the index, as an int."""
        self._abi_decl(symbol, "ptr", ["ptr"])
        arr = self._call_ret("ptr", symbol, [f"ptr {values[0]}"])
        self._abi_decl("ps_nd_scalar_i64", "i64", ["ptr"])
        return self._call_ret("i64", "ps_nd_scalar_i64", [f"ptr {arr}"])

    def _nd_tolist(self, expr: dict[str, Any], values: list[str]) -> str:
        """`tolist()`: the nested list. The runtime builds the list itself
        (a PsSeq of 8-byte cells, or a list of row lists), and a list value
        is a `ptr` at the ABI, so the runtime's result is the result."""
        self._abi_decl("ps_nd_tolist", "ptr", ["ptr"])
        return self._call_ret("ptr", "ps_nd_tolist", [f"ptr {values[0]}"])

    def _nd_element(self, expr: dict[str, Any], values: list[str]) -> str:
        """`a[i]` on a float array: the element as a double."""
        self._abi_decl("ps_nd_element", "double", ["ptr", "i64"])
        return self._call_ret("double", "ps_nd_element", [f"ptr {values[0]}", f"i64 {values[1]}"])

    def _nd_element_i64(self, expr: dict[str, Any], values: list[str]) -> str:
        """`a[i]` on an integer array: the element as an int."""
        self._abi_decl("ps_nd_element_i64", "i64", ["ptr", "i64"])
        return self._call_ret("i64", "ps_nd_element_i64", [f"ptr {values[0]}", f"i64 {values[1]}"])

    def _nd_setitem(self, expr: dict[str, Any], values: list[str]) -> str:
        """`a[i] = v`: the element write. The runtime takes the value as a
        double, so an int literal widens before the call."""
        value = self._to_double(expr, 2, values[2])
        self._abi_decl("ps_nd_setitem", "void", ["ptr", "i64", "double"])
        self._call_void("ps_nd_setitem", [f"ptr {values[0]}", f"i64 {values[1]}", f"double {value}"])
        return ""

    def _nd_getitem(self, expr: dict[str, Any], values: list[str]) -> str:
        """`a[i]` as an array: the zero-dimensional result."""
        self._abi_decl("ps_nd_getitem", "ptr", ["ptr", "i64"])
        return self._call_ret("ptr", "ps_nd_getitem", [f"ptr {values[0]}", f"i64 {values[1]}"])
