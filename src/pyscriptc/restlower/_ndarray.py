"""The pyscriptc_ndarray lowering (issue #496, M1).

The module name is the surface numpy spells, minus everything outside the
closed subset of the issue: creation from a shape or a list, the four
numeric dtypes, elementwise arithmetic between two same-shaped arrays or an
array and a scalar, whole-array reductions, the shape operations, step
slicing, boolean-mask indexing, and the list/bytes conversions. Everything
else fences with PS2001 naming this module — never a silent approximation.

The array is a flat buffer of fixed-width elements; the arithmetic is the
C loop in `runtime/ps_ndarray.c`. This file only checks shapes and dtypes
and hands the IR the symbol the emitter renders as the runtime call.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.tacc import tacc, tget, tset

# The dtypes of this subset, in the order the runtime's dtype codes spell.
_DTYPES: dict[str, int] = {
    "int32": 0,
    "int64": 1,
    "float32": 2,
    "float64": 3,
}


# The IR type of an ndarray value: the class carrier the emitter rides as a
# ptr, with the dtype in the type so the lowering can type-check two arrays
# without a runtime check.
#
# The dtype rides in the type's `label`, not in a `dtype` key: the dict IR
# round trip (`tirserde`) keeps the label and drops the extra key, so a dtype
# in its own key would be lost between the lowering and the emitter, and a
# float32 array would then arithmetic in float64.
def _nd_type(dtype: str, ndim: int = 1) -> dict[str, Any]:
    """The IR type of an ndarray value.

    The dtype and the rank ride in the type's `label` (`ndarray[float64,2]`),
    not in extra keys: the dict IR round trip (`tirserde`) keeps the label
    and drops the extra keys, so a dtype in its own key would be lost
    between the lowering and the emitter, and a float32 array would then
    arithmetic in float64."""
    return {"kind": "class", "name": "ndarray", "label": f"ndarray[{dtype},{ndim}]"}


def _nddtype_type(lo: Any) -> dict[str, Any]:
    """The `nddtype` object type: numpy's dtype as a value (issue #1925's
    T3 follow-up). A dtype is a small record carrying its name; the object
    exists so `np.int32` reads as a value, `arr.dtype` answers it, and the
    two compare equal - the spellings numpy programs write. The dtype of an
    array is static in this subset (it rides the type label), so every
    dtype object is constructed from a compile-time-known name."""
    if "nddtype" not in lo.classes:
        lo.classes["nddtype"] = {
            "fields": [{"name": "name", "type": {"kind": "str"}}],
            "methods": {},
            "synthetic": True,
        }
        lo.declared.add("nddtype")
    return {"kind": "class", "name": "nddtype", "label": "nddtype"}


def _nddtype_construct(lo: Any, dtype_name: str, span: dict[str, Any]) -> dict[str, Any]:
    """Construct the dtype object of a compile-time-known name.

    The cell allocates in the prelude like an optional box: the object is
    small (one str field) and the construction sites are the attribute read
    and `arr.dtype`, never an elementwise loop."""
    from pyscriptc.lower._core import _const_str  # noqa: PLC0415  # local import avoids the cycle
    from pyscriptc.lower._expr import _class_call, _name_node, _setattr_node  # noqa: PLC0415
    from pyscriptc.lower._expr_compare import _assign_node  # noqa: PLC0415

    typ = _nddtype_type(lo)
    dest = lo._temp("nddtype")
    tset(lo.locals, dest, typ)
    made = _class_call("nddtype", [], typ, span)
    lo.prelude.append(_assign_node(dest, made, span))
    box = _name_node(dest, typ, span)
    lo.prelude.append(_setattr_node(_name_node(dest, typ, span), "name", _const_str(dtype_name, span), span))
    return box


def _dtype_of(typ: dict[str, Any]) -> str:
    """The dtype an ndarray IR type carries, read back from its label."""
    return _label_parts(typ)[0]


def _ndim_of(typ: dict[str, Any]) -> int:
    """The rank an ndarray IR type carries, read back from its label."""
    return _label_parts(typ)[1]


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


def _is_nd(typ: dict[str, Any]) -> bool:
    return tget(typ, "kind") == "class" and tget(typ, "name") == "ndarray"


# The elementwise unary tier (the array-api standard's highest-frequency
# entries). The float family promotes an integer input to float64 and keeps
# float32 in float32; the preserving family keeps the array's dtype, both
# exactly numpy's rules (probe-verified against numpy 2.x).
_UNARY_FLOAT_FAMILY = {
    "sqrt",
    "exp",
    "expm1",
    "log",
    "log2",
    "log10",
    "log1p",
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "sinh",
    "cosh",
    "asinh",
    "acosh",
    "atanh",
    "cbrt",
    "exp2",
}
_UNARY_PRESERVING_FAMILY = {"abs", "sign", "floor", "ceil", "trunc", "round", "negative", "positive", "square"}


def _stack(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    """concatenate / vstack / hstack over the list of arrays, folded
    pairwise: the exact memory-layout work composes, and the promotion
    lattice of the pairwise folds is the lattice of the whole.

    vstack of 1-D inputs promotes each to a single row, the answer always
    rank two; hstack of 1-D inputs is the flat concatenation. The ranks of
    the inputs must agree, since the answer rank rides in the type label."""
    axis = None
    arrays: list[dict[str, Any]] = []
    if len(node.args) < 1:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes the list of arrays")
    first = node.args[0]
    if len(node.args) > 1:
        if attr in {"concatenate", "stack"}:
            if len(node.args) != 2:
                lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes the list and the axis")
            axis = lo._expr(node.args[1])
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes the list of arrays only")
    for keyword in node.keywords:
        if keyword.arg == "axis" and attr in {"concatenate", "stack"}:
            if axis is not None:
                lo.fail(node, "PS2003", "pyscriptc_ndarray.concatenate takes the axis once")
            axis = lo._expr(keyword.value)
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} keyword {keyword.arg} is not lowered")
    if not (isinstance(first, ast.List) or isinstance(first, ast.Tuple)):
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes a list of arrays")
    for element in first.elts:
        arrays.append(lo._expr(element))
    if len(arrays) < 2:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} joins two arrays or more")
    for arr in arrays:
        if not _is_nd(tacc(arr, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} elements are arrays")
    ndim = _ndim_of(tacc(arrays[0], "type"))
    for arr in arrays[1:]:
        if _ndim_of(tacc(arr, "type")) != ndim:
            lo.fail(node, "PS2004", f"pyscriptc_ndarray.{attr} takes arrays of one rank")
    dtype = _dtype_of(tacc(arrays[0], "type"))
    out_ndim = ndim
    if attr == "vstack" and ndim == 1:
        out_ndim = 2
    if attr == "stack":
        out_ndim = ndim + 1
    acc = arrays[0]
    acc_dtype = dtype
    for arr in arrays[1:]:
        acc_dtype = _promote_pair(acc_dtype, _dtype_of(tacc(arr, "type")))
        if attr == "stack":
            # The inputs fold through the flat concatenation in input
            # order; one re-striding pass inserts the new axis. Exact for
            # any count, unlike the pairwise new-axis join, which does
            # not compose: each fold would insert an axis of its own.
            zero = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
            acc = lo._abi_call(
                "pyscriptc_ndarray",
                "concat2",
                [acc, arr, zero],
                _nd_type(acc_dtype, ndim),
                "ps_nd_concat2",
                span,
            )
        elif attr == "concatenate":
            axis_arg = axis
            if axis_arg is None:
                axis_arg = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
            acc = lo._abi_call(
                "pyscriptc_ndarray",
                "concat2",
                [acc, arr, axis_arg],
                _nd_type(acc_dtype, out_ndim),
                "ps_nd_concat2",
                span,
            )
        elif attr == "vstack":
            acc = lo._abi_call(
                "pyscriptc_ndarray", "vstack", [acc, arr], _nd_type(acc_dtype, out_ndim), "ps_nd_vstack", span
            )
        else:
            acc = lo._abi_call(
                "pyscriptc_ndarray", "hstack", [acc, arr], _nd_type(acc_dtype, out_ndim), "ps_nd_hstack", span
            )
    if attr == "stack":
        axis_arg = axis
        if axis_arg is None:
            axis_arg = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
        count = {"kind": "const", "value": str(len(arrays)), "type": {"kind": "int"}, "span": span}
        acc = lo._abi_call(
            "pyscriptc_ndarray",
            "stack_flat",
            [arrays[0], acc, count, axis_arg],
            _nd_type(acc_dtype, out_ndim),
            "ps_nd_stack_flat",
            span,
        )
    return acc


def _where(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`where(cond, x, y)`: the elementwise selection over three
    broadcastable arrays. The dtype is the multiplication-table promotion
    of the two value sides; a Python scalar in a value position rides the
    weak promotion - an int scalar keeps the array dtype, a float scalar
    lifts an integer array to float64 but keeps a float array's width.
    The one-argument nonzero form stays fenced: it returns a tuple of
    index arrays, a shape the abi call cannot yet name."""
    if len(node.args) != 3 or node.keywords:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.where expects a condition and two value arrays")
    cond = lo._expr(node.args[0])
    x = lo._expr(node.args[1])
    y = lo._expr(node.args[2])
    if not _is_nd(tacc(cond, "type")):
        lo.fail(node, "PS1003", "pyscriptc_ndarray.where condition argument is an array")
    x_arr = _is_nd(tacc(x, "type"))
    y_arr = _is_nd(tacc(y, "type"))
    for side, is_arr in ((x, x_arr), (y, y_arr)):
        if not is_arr and tacc(tacc(side, "type"), "kind") not in {"int", "float"}:
            lo.fail(node, "PS1003", "pyscriptc_ndarray.where value arguments are arrays or scalars")
    if not x_arr and not y_arr:
        # The both-scalars form answers numpy's zero-dimensional array, a
        # shape the subset's ndarray does not spell.
        lo.fail(node, "PS1003", "pyscriptc_ndarray.where value arguments are arrays or scalars")
    arr = x if x_arr else y
    arr_dtype = _dtype_of(tacc(arr, "type"))

    def _fabricate(scalar: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """The weak-scalar reading: an int scalar rides the array dtype,
        a float scalar lifts an integer array to float64 but keeps the
        float width of a float array. The fabrication is a count-one
        array broadcasting replicates."""
        kind = tacc(tacc(scalar, "type"), "kind")
        if kind == "int":
            fab_dtype = arr_dtype
        elif arr_dtype in {"int32", "int64", "bool"}:
            fab_dtype = "float64"
        else:
            fab_dtype = arr_dtype
        tag = {"kind": "const", "value": str(_DTYPES[fab_dtype]), "type": {"kind": "int"}, "span": span}
        filled = lo._abi_call("pyscriptc_ndarray", "fill1", [tag, scalar], _nd_type(fab_dtype, 1), "ps_nd_fill1", span)
        return filled, fab_dtype

    if x_arr:
        ld = arr_dtype
    else:
        x, ld = _fabricate(x)
    if y_arr:
        rd = _dtype_of(tacc(y, "type"))
    else:
        y, rd = _fabricate(y)
    lf = ld in {"float32", "float64"}
    rf = rd in {"float32", "float64"}
    if lf or rf:
        out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
    elif ld == "int64" or rd == "int64":
        out_dtype = "int64"
    else:
        out_dtype = "int32"
    out = _nd_type(out_dtype, _ndim_of(tacc(arr, "type")))
    return lo._abi_call("pyscriptc_ndarray", "where", [cond, x, y], out, "ps_nd_where", span)


def _matmul(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`matmul(a, b)`: the matrix product, the same lowering `@` spells.
    The dtype follows the multiplication promotion table. The vector cases
    read the numpy way: a 1-D operand promotes to the row or the column
    and the answer drops the promoted dim. The vector-vector case answers
    a scalar the ndarray type does not spell, and the n-D stacked form
    stays fenced."""
    if len(node.args) != 2 or node.keywords:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.matmul expects exactly two arrays")
    left = lo._expr(node.args[0])
    right = lo._expr(node.args[1])
    if not _is_nd(tacc(left, "type")) or not _is_nd(tacc(right, "type")):
        lo.fail(node, "PS1003", "pyscriptc_ndarray.matmul arguments are arrays")
    ln = _ndim_of(tacc(left, "type"))
    rn = _ndim_of(tacc(right, "type"))
    if ln == 1 and rn == 1:
        lo.fail(node, "PS2004", "pyscriptc_ndarray.matmul of two vectors answers a scalar the subset does not spell")
    if ln > 2 or rn > 2:
        lo.fail(node, "PS2004", "pyscriptc_ndarray.matmul is the matrix product")
    out_ndim = 2 if ln == 2 and rn == 2 else 1
    ld = _dtype_of(tacc(left, "type"))
    rd = _dtype_of(tacc(right, "type"))
    lf = ld in {"float32", "float64"}
    rf = rd in {"float32", "float64"}
    if lf or rf:
        out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
    elif ld == "int64" or rd == "int64":
        out_dtype = "int64"
    else:
        out_dtype = "int32"
    out = _nd_type(out_dtype, out_ndim)
    return lo._abi_call("pyscriptc_ndarray", "matmul", [left, right], out, "ps_nd_matmul", span)


def _unary(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> dict[str, Any]:
    """`sqrt(a)` and the rest of the elementwise unary tier: one array in,
    one array out, elementwise. The output dtype is numpy's promotion: the
    transcendental family floats (float32 stays float32, everything else
    float64), the abs/floor family preserves the input dtype."""
    if len(node.args) != 1 or node.keywords:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
    recv = lo._expr(node.args[0])
    if not _is_nd(tacc(recv, "type")):
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
    dtype = _dtype_of(tacc(recv, "type"))
    if attr in _UNARY_FLOAT_FAMILY and dtype != "float32":
        dtype = "float64"
    out = _nd_type(dtype, _ndim_of(tacc(recv, "type")))
    return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, f"ps_nd_{attr}", span)


def _broadcast_ndim(left: dict[str, Any], right: dict[str, Any]) -> int:
    """The output rank of an elementwise pair: numpy left-pads the
    smaller-rank shape with ones, so the rank is the larger input rank -
    and both input ranks are static in the type label."""
    return max(_ndim_of(tacc(left, "type")), _ndim_of(tacc(right, "type")))


def _scalar_operand(lo: Any, scalar: dict[str, Any], arr_dtype: str, span: dict[str, Any]) -> dict[str, Any]:
    """The weak-scalar fabrication: an int scalar rides the array dtype,
    a float scalar lifts an integer array to float64 but keeps a float
    array width. The count-one array broadcasting replicates."""
    kind = tacc(tacc(scalar, "type"), "kind")
    if kind == "int":
        fab_dtype = arr_dtype
    elif arr_dtype in {"int32", "int64", "bool"}:
        fab_dtype = "float64"
    else:
        fab_dtype = arr_dtype
    tag = {"kind": "const", "value": str(_DTYPES[fab_dtype]), "type": {"kind": "int"}, "span": span}
    return lo._abi_call("pyscriptc_ndarray", "fill1", [tag, scalar], _nd_type(fab_dtype, 1), "ps_nd_fill1", span)


def _binary_operands(lo: Any, node: ast.Call, span: dict[str, Any], attr: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The two operands of an elementwise binary module function: arrays,
    or a Python scalar riding the weak promotion as a fabricated count-one
    array - numpy reads np.maximum(x, 0) the way the operator spellings
    read x + 0. The both-scalars form answers a zero-dimensional array the
    subset does not spell and stays fenced."""
    left = lo._expr(node.args[0])
    right = lo._expr(node.args[1])
    l_arr = _is_nd(tacc(left, "type"))
    r_arr = _is_nd(tacc(right, "type"))
    if not l_arr and not r_arr:
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} arguments are arrays or scalars")
    for side, is_arr in ((left, l_arr), (right, r_arr)):
        if not is_arr and tacc(tacc(side, "type"), "kind") not in {"int", "float"}:
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} arguments are arrays or scalars")
    arr_dtype = _dtype_of(tacc(left, "type")) if l_arr else _dtype_of(tacc(right, "type"))
    if not l_arr:
        left = _scalar_operand(lo, left, arr_dtype, span)
    if not r_arr:
        right = _scalar_operand(lo, right, arr_dtype, span)
    return left, right


def _promote_pair(ld: str, rd: str) -> str:
    """The multiplication-table promotion of two dtype labels: a float
    either side floats the result (float32 only when both are float32),
    an int64 either side widens to int64."""
    lf = ld in {"float32", "float64"}
    rf = rd in {"float32", "float64"}
    if lf or rf:
        return "float32" if ld == "float32" and rd == "float32" else "float64"
    if ld == "int64" or rd == "int64":
        return "int64"
    return "int32"


def _ndarray_call(
    lo: Any, node: ast.Call, span: dict[str, Any], expect: dict[str, Any] | None, attr: str
) -> dict[str, Any]:
    """The module-level entry points."""
    if attr == "array":
        return _array(lo, node, span)
    if attr == "zeros":
        return _filled(lo, node, span, "zeros", 0.0)
    if attr == "ones":
        return _filled(lo, node, span, "ones", 1.0)
    if attr == "full":
        return _full(lo, node, span)
    if attr == "arange":
        return _arange(lo, node, span)
    if attr == "dot":
        # The vector dot product of two 1-D arrays answers a scalar, the
        # 2-D forms are the matrix product, the vector-matrix forms the
        # matmul vector shapes. The ranks are static, so the answer rank
        # is spellable here even though the operator spellings fence it.
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.dot expects exactly two arrays")
        x = lo._expr(node.args[0])
        y = lo._expr(node.args[1])
        if not _is_nd(tacc(x, "type")) or not _is_nd(tacc(y, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.dot arguments are arrays")
        xn = _ndim_of(tacc(x, "type"))
        yn = _ndim_of(tacc(y, "type"))
        ld = _dtype_of(tacc(x, "type"))
        rd = _dtype_of(tacc(y, "type"))
        out_dtype = _promote_pair(ld, rd)
        if xn == 1 and yn == 1:
            scalar: dict[str, Any] = {"kind": "int"} if out_dtype in {"int32", "int64"} else {"kind": "float"}
            return lo._abi_call("pyscriptc_ndarray", "dot", [x, y], scalar, "ps_nd_vdot", span)
        if xn > 2 or yn > 2:
            lo.fail(node, "PS2004", "pyscriptc_ndarray.dot is lowered for vectors and matrices")
        out_ndim = 2 if xn == 2 and yn == 2 else 1
        out = _nd_type(out_dtype, out_ndim)
        return lo._abi_call("pyscriptc_ndarray", "dot", [x, y], out, "ps_nd_matmul", span)
    if attr == "unique":
        # The sorted unique values, the bare form. The tuple-returning
        # keyword forms (return_index and company) stay fenced: the abi
        # cannot spell the tuple. nan collapses to one the numpy way.
        if len(node.args) != 1:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.unique expects exactly one array")
        for keyword in node.keywords:
            lo.fail(
                node, "PS2001", f"pyscriptc_ndarray.unique keyword {keyword.arg} answers a tuple the abi cannot spell"
            )
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.unique argument is an array")
        if _ndim_of(tacc(recv, "type")) != 1:
            lo.fail(node, "PS2004", "pyscriptc_ndarray.unique is lowered for 1-D arrays")
        out = _nd_type(_dtype_of(tacc(recv, "type")), 1)
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, "ps_nd_unique", span)
    if attr == "flatnonzero":
        # The flat indices of the nonzero elements: the common 1-D use
        # of nonzero without the tuple the abi cannot spell.
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.flatnonzero expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.flatnonzero argument is an array")
        out = _nd_type("int64", 1)
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, "ps_nd_flatnonzero", span)
    if attr == "count_nonzero":
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.count_nonzero expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.count_nonzero argument is an array")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], {"kind": "int"}, "ps_nd_count_nonzero", span)
    if attr == "split":
        # The 1-D division into pieces, answering the list of subarrays.
        # The equal-sections form takes an int, the cut form the index
        # array; multi-dimensional splitting stays fenced.
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.split takes the array and the sections")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.split argument is an array")
        if _ndim_of(tacc(recv, "type")) != 1:
            lo.fail(node, "PS2004", "pyscriptc_ndarray.split is lowered for 1-D arrays")
        dtype = _dtype_of(tacc(recv, "type"))
        piece = _nd_type(dtype, 1)
        out = {"kind": "list", "elem": piece}
        sections = lo._expr(node.args[1])
        if tacc(tacc(sections, "type"), "kind") == "int":
            return lo._abi_call("pyscriptc_ndarray", "split", [recv, sections], out, "ps_nd_split_n", span)
        if _is_nd(tacc(sections, "type")):
            return lo._abi_call("pyscriptc_ndarray", "split", [recv, sections], out, "ps_nd_split_indices", span)
        lo.fail(node, "PS1003", "pyscriptc_ndarray.split sections are an int or an index array")
    if attr in {"concatenate", "vstack", "hstack", "stack"}:
        return _stack(lo, node, span, attr)
    if attr == "take":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.take expects the array and the indices")
        recv = lo._expr(node.args[0])
        indices = lo._expr(node.args[1])
        if not _is_nd(tacc(recv, "type")) or not _is_nd(tacc(indices, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.take arguments are arrays")
        out = _nd_type(_dtype_of(tacc(recv, "type")), _ndim_of(tacc(indices, "type")))
        return lo._abi_call("pyscriptc_ndarray", "take", [recv, indices], out, "ps_nd_take", span)
    if attr == "pad":
        # The constant zero border. The width spells: an int pads every
        # dim both sides, a [before, after] pair the 1-D case.
        constant = None
        for keyword in node.keywords:
            if keyword.arg == "constant_values":
                constant = lo._expr(keyword.value)
            else:
                lo.fail(node, "PS2003", f"pyscriptc_ndarray.pad keyword {keyword.arg} is not lowered")
        if constant is not None:
            lo.fail(node, "PS2001", "pyscriptc_ndarray.pad constant_values is not yet lowered")
        if len(node.args) != 2:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.pad expects the array and the width")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.pad argument is an array")
        ndim = _ndim_of(tacc(recv, "type"))
        width_node = node.args[1]
        if isinstance(width_node, ast.Constant) and isinstance(width_node.value, int):
            w = lo._expr(width_node)
            widths = []
            for _ in range(ndim):
                widths.append(w)
                widths.append(w)
        elif isinstance(width_node, ast.List) and len(width_node.elts) == 2 and ndim == 1:
            widths = [lo._expr(elt) for elt in width_node.elts]
        else:
            lo.fail(
                node,
                "PS2003",
                "pyscriptc_ndarray.pad width is an int or the 1-D [before, after] pair",
            )
        out = tacc(recv, "type")
        return lo._abi_call("pyscriptc_ndarray", "pad", [recv, *widths], out, "ps_nd_pad", span)
    if attr == "expand_dims":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.expand_dims expects the array and the axis")
        recv = lo._expr(node.args[0])
        axis = lo._expr(node.args[1])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.expand_dims argument is an array")
        out = _nd_type(_dtype_of(tacc(recv, "type")), _ndim_of(tacc(recv, "type")) + 1)
        return lo._abi_call("pyscriptc_ndarray", "expand_dims", [recv, axis], out, "ps_nd_expand_dims", span)
    if attr == "squeeze":
        # The bare squeeze drops every dim of one, a rank the runtime
        # shape decides - not spellable in the static type label. The
        # axis form drops the one named dim and the rank is static.
        if len(node.args) != 2 or node.keywords:
            lo.fail(
                node,
                "PS2003",
                "pyscriptc_ndarray.squeeze lowers the axis form: the bare squeeze answer rank is shape-dependent",
            )
        recv = lo._expr(node.args[0])
        axis = lo._expr(node.args[1])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.squeeze argument is an array")
        if _ndim_of(tacc(recv, "type")) < 2:
            lo.fail(node, "PS2004", "pyscriptc_ndarray.squeeze takes a multi-dimensional array")
        out = _nd_type(_dtype_of(tacc(recv, "type")), _ndim_of(tacc(recv, "type")) - 1)
        return lo._abi_call("pyscriptc_ndarray", "squeeze", [recv, axis], out, "ps_nd_squeeze_axis", span)
    if attr == "tile":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.tile expects the array and the reps")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.tile argument is an array")
        reps_node = node.args[1]
        in_ndim = _ndim_of(tacc(recv, "type"))
        if isinstance(reps_node, ast.List):
            reps = [lo._expr(elt) for elt in reps_node.elts]
            out_ndim = max(in_ndim, len(reps))
        elif isinstance(reps_node, ast.Constant) and isinstance(reps_node.value, int):
            reps = [lo._expr(reps_node)]
            out_ndim = in_ndim
        else:
            lo.fail(
                node,
                "PS2003",
                "pyscriptc_ndarray.tile reps are a literal int or list: the output rank is static",
            )
        # numpy left-pads the shorter of the shape and the reps; the
        # runtime reads one entry per output dim, packed the way the
        # creation extents pack.
        padded = [{"kind": "const", "value": "1", "type": {"kind": "int"}, "span": span}] * (
            out_ndim - len(reps)
        ) + reps
        data = {"kind": "const", "value": str(out_ndim), "type": {"kind": "int"}, "span": span}
        out = _nd_type(_dtype_of(tacc(recv, "type")), out_ndim)
        return lo._abi_call("pyscriptc_ndarray", "tile", [recv, data, *padded], out, "ps_nd_tile", span)
    if attr == "repeat":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.repeat expects the array and the count or counts")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.repeat argument is an array")
        counts = lo._expr(node.args[1])
        out = _nd_type(_dtype_of(tacc(recv, "type")), 1)
        if _is_nd(tacc(counts, "type")):
            return lo._abi_call("pyscriptc_ndarray", "repeat", [recv, counts], out, "ps_nd_repeat_counts", span)
        if tacc(tacc(counts, "type"), "kind") == "int":
            return lo._abi_call("pyscriptc_ndarray", "repeat", [recv, counts], out, "ps_nd_repeat_uniform", span)
        lo.fail(node, "PS1003", "pyscriptc_ndarray.repeat count is an int or an integer array")
    if attr in {"triu", "tril", "diag"}:
        if not 1 <= len(node.args) <= 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects the array and optionally the offset")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        if len(node.args) == 2:
            k = lo._expr(node.args[1])
        else:
            k = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
        ndim = _ndim_of(tacc(recv, "type"))
        if attr == "diag":
            if ndim == 1:
                out = _nd_type(_dtype_of(tacc(recv, "type")), 2)
            elif ndim == 2:
                out = _nd_type(_dtype_of(tacc(recv, "type")), 1)
            else:
                lo.fail(node, "PS2004", "pyscriptc_ndarray.diag takes a 1-D or 2-D array")
        else:
            if ndim != 2:
                lo.fail(node, "PS2004", f"pyscriptc_ndarray.{attr} takes a 2-D array")
            out = tacc(recv, "type")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv, k], out, f"ps_nd_{attr}", span)
    if attr == "trace":
        if not 1 <= len(node.args) <= 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.trace expects the array and optionally the offset")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.trace argument is an array")
        if _ndim_of(tacc(recv, "type")) != 2:
            lo.fail(node, "PS2004", "pyscriptc_ndarray.trace takes a 2-D array")
        if len(node.args) == 2:
            offset = lo._expr(node.args[1])
        else:
            offset = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
        dt = _dtype_of(tacc(recv, "type"))
        if dt in {"float32", "float64"}:
            return lo._abi_call("pyscriptc_ndarray", "trace", [recv, offset], {"kind": "float"}, "ps_nd_trace", span)
        return lo._abi_call("pyscriptc_ndarray", "trace", [recv, offset], {"kind": "int"}, "ps_nd_trace_i64", span)
    if attr == "flip":
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.flip expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.flip argument is an array")
        return lo._abi_call("pyscriptc_ndarray", "flip", [recv], tacc(recv, "type"), "ps_nd_flip", span)
    if attr == "roll":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.roll expects the array and the shift")
        recv = lo._expr(node.args[0])
        shift = lo._expr(node.args[1])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.roll argument is an array")
        return lo._abi_call("pyscriptc_ndarray", "roll", [recv, shift], tacc(recv, "type"), "ps_nd_roll", span)
    if attr in {"eye", "identity"}:
        dtype = "float64"
        positional = [lo._expr(arg) for arg in node.args]
        kws = {}
        for keyword in node.keywords:
            if keyword.arg == "dtype":
                dtype = _dtype_arg(lo, node, keyword.value, dtype)
            elif keyword.arg in {"k", "m"}:
                kws[keyword.arg] = lo._expr(keyword.value)
            else:
                lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} keyword {keyword.arg} is not lowered")
        if attr == "identity":
            if len(positional) != 1 or "m" in kws or "k" in kws:
                lo.fail(node, "PS2003", "pyscriptc_ndarray.identity expects exactly one extent")
            n = positional[0]
            m = positional[0]
            k = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
        else:
            if not 1 <= len(positional) <= 2:
                lo.fail(node, "PS2003", "pyscriptc_ndarray.eye expects the extents")
            n = positional[0]
            if len(positional) == 2:
                m = positional[1]
            elif "m" in kws:
                m = kws["m"]
            else:
                m = positional[0]
            k = kws.get("k", {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span})
        tag = {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span}
        out = _nd_type(dtype, 2)
        return lo._abi_call("pyscriptc_ndarray", attr, [tag, n, m, k], out, "ps_nd_eye", span)
    if attr == "linspace":
        return _linspace(lo, node, span)
    if attr == "concatenate":
        return _pair(lo, node, span, "concatenate", "ps_nd_concatenate")
    if attr == "stack":
        return _pair(lo, node, span, "stack", "ps_nd_stack")
    if attr == "fromlist":
        return _fromlist(lo, node, span)
    if attr == "matmul":
        return _matmul(lo, node, span)
    if attr == "where":
        return _where(lo, node, span)
    if attr in {"all", "any"}:
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], {"kind": "bool"}, f"ps_nd_{attr}", span)
    if attr == "nan_to_num":
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.nan_to_num expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.nan_to_num argument is an array")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], tacc(recv, "type"), "ps_nd_nan_to_num", span)
    if attr in {"deg2rad", "rad2deg"}:
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        dtype = _dtype_of(tacc(recv, "type"))
        out_dtype = "float32" if dtype == "float32" else "float64"
        out = _nd_type(out_dtype, _ndim_of(tacc(recv, "type")))
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, f"ps_nd_{attr}", span)
    if attr in {"logical_and", "logical_or", "logical_xor"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        out = _nd_type("bool", _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{attr}", span)
    if attr == "logical_not":
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.logical_not expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.logical_not argument is an array")
        out = _nd_type("bool", _ndim_of(tacc(recv, "type")))
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, "ps_nd_logical_not", span)
    if attr in {"bitwise_and", "bitwise_or", "bitwise_xor", "left_shift", "right_shift"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        for dtype in (ld, rd):
            if dtype not in {"int32", "int64", "bool"}:
                lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} operands are integer arrays")
        if ld == "bool" and rd == "bool":
            # numpy keeps a bool pair bool: the bitwise op is the logical
            # one over the bits.
            out_dtype = "bool"
        else:
            out_dtype = _promote_pair(ld if ld != "bool" else "int32", rd if rd != "bool" else "int32")
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{attr}", span)
    if attr in {"bitwise_not", "invert"}:
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        if _dtype_of(tacc(recv, "type")) not in {"int32", "int64"}:
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} operand is an integer array")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], tacc(recv, "type"), "ps_nd_bitwise_not", span)
    if attr in {"pow", "power", "atan2", "hypot"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        out_dtype = _promote_pair(ld, rd)
        if attr in {"atan2", "hypot"} and out_dtype in {"int32", "int64"}:
            out_dtype = "float64"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        symbol = "ps_nd_pow" if attr in {"pow", "power"} else f"ps_nd_{attr}"
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, symbol, span)
    if attr == "clip":
        if len(node.args) != 3 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.clip expects (array, min, max) with scalar bounds")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.clip's first argument is an array")
        bounds = [lo._expr(node.args[1]), lo._expr(node.args[2])]
        for bound in bounds:
            if tacc(tacc(bound, "type"), "kind") not in {"int", "float"}:
                lo.fail(node, "PS1003", "pyscriptc_ndarray.clip bounds are scalars")
        dt = _dtype_of(tacc(recv, "type"))
        has_float = any(tacc(tacc(bound, "type"), "kind") == "float" for bound in bounds)
        if dt in {"float32", "float64"}:
            out_dtype = dt
        elif has_float:
            out_dtype = "float64"
        else:
            out_dtype = dt
        call_args = [
            recv,
            {"kind": "const", "value": str(_DTYPES[out_dtype]), "type": {"kind": "int"}, "span": span},
            bounds[0],
            bounds[1],
        ]
        out = _nd_type(out_dtype, _ndim_of(tacc(recv, "type")))
        return lo._abi_call("pyscriptc_ndarray", "clip", call_args, out, "ps_nd_clip", span)
    if attr == "copysign":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.copysign expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        lf = ld in {"float32", "float64"}
        rf = rd in {"float32", "float64"}
        if lf or rf:
            out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
        else:
            out_dtype = "float64"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", "copysign", [left, right], out, "ps_nd_copysign", span)
    if attr in {"fmod", "fmax", "fmin"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        lf = ld in {"float32", "float64"}
        rf = rd in {"float32", "float64"}
        if lf or rf:
            out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
        elif ld == "int64" or rd == "int64":
            out_dtype = "int64"
        else:
            out_dtype = "int32"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{attr}", span)
    if attr == "heaviside":
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.heaviside expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        # numpy answers float64 whatever the inputs spell.
        out = _nd_type("float64", _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", "heaviside", [left, right], out, "ps_nd_heaviside", span)
    if attr in {"ldexp", "nextafter"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        if attr == "ldexp" and _dtype_of(tacc(right, "type")) not in {"int32", "int64"}:
            # The exponent scalar is always an integer in numpy's reading:
            # a Python int in the exponent position fabricates as int32
            # whatever the value side spells - the generic weak fabrication
            # would ride the float dtype and refuse below.
            right_orig = lo._expr(node.args[1])
            if not _is_nd(tacc(right_orig, "type")) and tacc(tacc(right_orig, "type"), "kind") == "int":
                tag = {"kind": "const", "value": str(_DTYPES["int32"]), "type": {"kind": "int"}, "span": span}
                right = lo._abi_call(
                    "pyscriptc_ndarray", "fill1", [tag, right_orig], _nd_type("int32", 1), "ps_nd_fill1", span
                )
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        if attr == "ldexp":
            # ldexp scales by a power of two: the exponent side is the
            # integer array, the value side keeps its float width -
            # float32 stays float32.
            if rd not in {"int32", "int64"}:
                lo.fail(node, "PS1003", "pyscriptc_ndarray.ldexp exponent argument is an integer array")
            out_dtype = "float32" if ld == "float32" else "float64"
        else:
            if ld in {"float32", "float64"} or rd in {"float32", "float64"}:
                out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
            else:
                out_dtype = "float64"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{attr}", span)
    if attr in {"gcd", "lcm"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        if ld in {"float32", "float64"} or rd in {"float32", "float64"}:
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} operands are integer arrays")
        out_dtype = "int64" if ld == "int64" or rd == "int64" else "int32"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{attr}", span)
    if attr in {"signbit", "reciprocal"}:
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        if attr == "signbit":
            out = _nd_type("bool", _ndim_of(tacc(recv, "type")))
        else:
            out = tacc(recv, "type")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, f"ps_nd_{attr}", span)
    if attr in {"isnan", "isinf", "isfinite"}:
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        out = _nd_type("bool", _ndim_of(tacc(recv, "type")))
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, f"ps_nd_{attr}", span)
    if attr in {"add", "subtract", "multiply", "divide", "true_divide", "floor_divide", "mod", "remainder"}:
        # The module spellings of the arithmetic operators, over the same
        # runtime symbols and the same promotion table. The scalar forms
        # ride the weak fabrication the way np.maximum(x, 0) does.
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        symbol = {
            "add": "add",
            "subtract": "sub",
            "multiply": "mul",
            "divide": "div",
            "true_divide": "div",
            "floor_divide": "floordiv",
            "mod": "mod",
            "remainder": "mod",
        }[attr]
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        if symbol == "div":
            out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
        elif ld in {"float32", "float64"} or rd in {"float32", "float64"}:
            out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
        elif ld == "int64" or rd == "int64":
            out_dtype = "int64"
        else:
            out_dtype = "int32"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{symbol}", span)
    if attr in {"maximum", "minimum"}:
        if len(node.args) != 2 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly two arrays")
        left, right = _binary_operands(lo, node, span, attr)
        ld = _dtype_of(tacc(left, "type"))
        rd = _dtype_of(tacc(right, "type"))
        lf = ld in {"float32", "float64"}
        rf = rd in {"float32", "float64"}
        if lf or rf:
            out_dtype = "float32" if ld == "float32" and rd == "float32" else "float64"
        elif ld == "int64" or rd == "int64":
            out_dtype = "int64"
        else:
            out_dtype = "int32"
        out = _nd_type(out_dtype, _broadcast_ndim(left, right))
        return lo._abi_call("pyscriptc_ndarray", attr, [left, right], out, f"ps_nd_{attr}", span)
    if attr in {"cumsum", "cumprod"}:
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} argument is an array")
        in_dtype = _dtype_of(tacc(recv, "type"))
        scan_dtype = "int64" if in_dtype in {"int32", "int64"} else in_dtype
        out = _nd_type(scan_dtype, 1)
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, f"ps_nd_{attr}", span)
    if attr == "sort":
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.sort expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.sort argument is an array")
        return lo._abi_call("pyscriptc_ndarray", "sort", [recv], tacc(recv, "type"), "ps_nd_sort", span)
    if attr == "argsort":
        if len(node.args) != 1 or node.keywords:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.argsort expects exactly one array")
        recv = lo._expr(node.args[0])
        if not _is_nd(tacc(recv, "type")):
            lo.fail(node, "PS1003", "pyscriptc_ndarray.argsort argument is an array")
        out = _nd_type("int64", 1)
        return lo._abi_call("pyscriptc_ndarray", "argsort", [recv], out, "ps_nd_argsort", span)
    if attr in _UNARY_FLOAT_FAMILY or attr in _UNARY_PRESERVING_FAMILY:
        return _unary(lo, node, span, attr)
    lo.fail(node, "PS2001", f"pyscriptc_ndarray.{attr} is not in the lowered subset of pyscriptc_ndarray")
    raise AssertionError("unreachable")


def _is_dtype_spelling(node: ast.expr) -> bool:
    """A dtype name in the issue's spelling: a string constant or an
    attribute such as `np.float64`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value in _DTYPES
    return isinstance(node, ast.Attribute)


def _nd_module_alias(lo: Any, name: str) -> bool:
    """True when `name` binds the ndarray module, under any alias.

    The alias is the program's choice: `import pyscriptc_ndarray as np`
    and `import pyscriptc_ndarray as n` bind the same module, and the
    dtype attribute (`np.float64`, `n.float64`) rides the binding, not
    the spelling of the alias."""
    binding = getattr(lo, "bindings", {}).get(name)
    if binding is not None:
        return binding.kind == "module" and binding.module == "pyscriptc_ndarray"
    # No binding for the name (an import inside the function body the
    # binding scan did not see): the historical `np` spelling still works.
    return name == "np"


def _dtype_arg(lo: Any, node: ast.Call, value: ast.expr, default: str) -> str:
    """The `dtype=` argument: one of the four names, as a constant."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        name = value.value
        if name not in _DTYPES:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray dtype {name} is not in the subset")
        return name
    if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
        # The `np.int32` spelling: the same four names ride the attribute,
        # under whatever alias the program bound the module to.
        if value.attr in _DTYPES and _nd_module_alias(lo, value.value.id):
            return value.attr
        if value.attr in _DTYPES:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray dtype {value.value.id}.{value.attr} does not name the module")
        lo.fail(node, "PS2003", f"pyscriptc_ndarray dtype {value.value.id}.{value.attr} is not in the subset")
    if value is node.args[0] and isinstance(value, ast.Constant) and isinstance(value.value, str):
        return _dtype_arg(lo, node, value, default)
    lo.fail(node, "PS2003", "pyscriptc_ndarray dtype is one of 'int32', 'int64', 'float32', 'float64'")
    raise AssertionError("unreachable")


def _array(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`array(dtype, data)` and numpy's own `array(data, dtype=...)`.

    The issue's spelling puts the dtype first; numpy's puts the data
    first. Both lower, and the choice is the first argument's kind: a
    dtype name (a string or a `np.int32` attribute) means the dtype
    comes first, a list means the data does. A dtype keyword wins over
    the data-first reading."""
    dtype = "float64"
    data_node: ast.expr | None = None
    dtype_node: ast.expr | None = None
    for keyword in node.keywords:
        if keyword.arg == "dtype":
            dtype_node = keyword.value
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.array keyword {keyword.arg} is not lowered")
    args_nodes = list(node.args)
    if len(args_nodes) == 2:
        if _is_dtype_spelling(args_nodes[0]):
            dtype_node = dtype_node if dtype_node is not None else args_nodes[0]
            data_node = args_nodes[1]
        else:
            data_node = args_nodes[0]
            if dtype_node is None:
                dtype_node = args_nodes[1]
    elif len(args_nodes) == 1:
        data_node = args_nodes[0]
    else:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.array expects (dtype, data) or (data, dtype)")
    if data_node is None:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.array expects a data list")
    if dtype_node is not None:
        dtype = _dtype_arg(lo, node, dtype_node, dtype)
    data = lo._expr(data_node)
    if tacc(tacc(data, "type"), "kind") != "list" or tacc(tacc(tacc(data, "type"), "elem"), "kind") not in {
        "int",
        "float",
    }:
        lo.fail(node, "PS1003", "pyscriptc_ndarray.array data is a flat list of numbers")
    is_int = tacc(tacc(tacc(data, "type"), "elem"), "kind") == "int"
    if dtype_node is None and is_int:
        # numpy's inference: a list of Python ints is an int64 array.
        dtype = "int64"
    symbol = "ps_nd_from_seq"
    args = [
        {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span},
        data,
        {"kind": "const", "value": "1" if is_int else "0", "type": {"kind": "int"}, "span": span},
    ]
    expr = lo._abi_call("pyscriptc_ndarray", "array", args, _nd_type(dtype), symbol, span)
    return expr


def _shape_args(lo: Any, node: ast.Call, span: dict[str, Any], what: str) -> list[dict[str, Any]]:
    """The shape: a list of ints, or one or more int arguments. The shape is
    normalized to a list[int] the runtime reads as ndim plus the extents."""
    if len(node.args) == 1 and node.args[0].__class__.__name__ == "List":
        shape_node = node.args[0]
        dims = [lo._expr(elt) for elt in shape_node.elts]
    else:
        dims = [lo._expr(arg) for arg in node.args]
    if not dims:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{what} needs a shape")
    if len(dims) > 4:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{what} lowers up to 4 dimensions")
    for dim in dims:
        if tacc(tacc(dim, "type"), "kind") != "int":
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{what} shape is a list of ints")
    return dims


def _filled(lo: Any, node: ast.Call, span: dict[str, Any], what: str, value: float) -> dict[str, Any]:
    """`zeros(shape...)` and `ones(shape...)`: the dtype keyword is
    optional and defaults to float64."""
    dtype = "float64"
    for keyword in node.keywords:
        if keyword.arg == "dtype":
            dtype = _dtype_arg(lo, node, keyword.value, dtype)
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{what} keyword {keyword.arg} is not lowered")
    dims = _shape_args(lo, node, span, what)
    ndim = len(dims)
    call_args = [
        {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span},
        {"kind": "const", "value": str(ndim), "type": {"kind": "int"}, "span": span},
    ]
    call_args.extend(dims)
    # The runtime reads the shape through a pointer, so the emitter takes a
    # stack slot: the shape rides as ndim plus a pointer to the extents.
    # The arg count is the contract (the dtype, the ndim, then one arg per
    # extent), because the dict IR round trip keeps no extra key on the
    # call for the emitter to read the ndim off.
    return lo._abi_call("pyscriptc_ndarray", what, call_args, _nd_type(dtype, ndim), f"ps_nd_{what}", span)


def _full(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`full(shape..., value)`: the shape, then the fill value.

    The dtype keyword is optional; without it the value decides, numpy's
    rule: a Python int fills an int64 array, a Python float a float64 one."""
    if len(node.args) != 2:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.full expects (shape, value)")
    dtype: str | None = None
    for keyword in node.keywords:
        if keyword.arg == "dtype":
            dtype = _dtype_arg(lo, node, keyword.value, "float64")
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.full keyword {keyword.arg} is not lowered")
    fill = lo._expr(node.args[1])
    if tacc(tacc(fill, "type"), "kind") not in {"int", "float"}:
        lo.fail(node, "PS1003", "pyscriptc_ndarray.full value is a number")
    # A shape literal is a list of ints; the value is the last argument.
    if isinstance(node.args[0], ast.List):
        dims = [lo._expr(elt) for elt in node.args[0].elts]
    else:
        # The one-argument-per-dimension spelling needs the fill value to
        # be the last argument, so every argument but the last is a dim.
        dims = [lo._expr(arg) for arg in node.args[:-1]]
        if not dims:
            lo.fail(node, "PS2003", "pyscriptc_ndarray.full needs a shape")
    if len(dims) > 4:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.full lowers up to 4 dimensions")
    for dim in dims:
        if tacc(tacc(dim, "type"), "kind") != "int":
            lo.fail(node, "PS1003", "pyscriptc_ndarray.full shape is a list of ints")
    if dtype is None:
        dtype = "int64" if tacc(tacc(fill, "type"), "kind") == "int" else "float64"
    ndim = len(dims)
    call_args = [
        {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span},
        {"kind": "const", "value": str(ndim), "type": {"kind": "int"}, "span": span},
    ]
    call_args.extend(dims)
    call_args.append(fill)
    # The arg count is the contract (the dtype, the ndim, one arg per
    # extent, then the fill value); see `_filled`.
    return lo._abi_call("pyscriptc_ndarray", "full", call_args, _nd_type(dtype, ndim), "ps_nd_full", span)


def _arange(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`arange(start, stop, step)` or `arange(stop)`: the dtype keyword is
    optional and defaults to numpy's rule, int64 for all-integer arguments
    and float64 when any argument is a float."""
    dtype: str | None = None
    for keyword in node.keywords:
        if keyword.arg == "dtype":
            dtype = _dtype_arg(lo, node, keyword.value, "int64")
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.arange keyword {keyword.arg} is not lowered")
    args = [lo._expr(arg) for arg in node.args]
    if len(args) == 1:
        start = {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span}
        stop = args[0]
        step = {"kind": "const", "value": "1", "type": {"kind": "int"}, "span": span}
    elif len(args) in {2, 3}:
        start = args[0]
        stop = args[1]
        step = args[2] if len(args) == 3 else {"kind": "const", "value": "1", "type": {"kind": "int"}, "span": span}
    else:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.arange expects 1 to 3 arguments")
    for arg in (start, stop, step):
        if tacc(tacc(arg, "type"), "kind") not in {"int", "float"}:
            lo.fail(node, "PS1003", "pyscriptc_ndarray.arange arguments are numbers")
    if dtype is None:
        # numpy's default: a float argument anywhere floats the range.
        dtype = "float64" if any(tacc(tacc(arg, "type"), "kind") == "float" for arg in (start, stop, step)) else "int64"
    call_args = [
        {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span},
        start,
        stop,
        step,
    ]
    return lo._abi_call("pyscriptc_ndarray", "arange", call_args, _nd_type(dtype), "ps_nd_arange", span)


def _linspace(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`linspace(start, stop, num)`: the endpoint included."""
    dtype = "float64"
    for keyword in node.keywords:
        if keyword.arg == "dtype":
            dtype = _dtype_arg(lo, node, keyword.value, dtype)
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.linspace keyword {keyword.arg} is not lowered")
    if len(node.args) != 3:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.linspace expects (start, stop, num)")
    args = [lo._expr(arg) for arg in node.args]
    for arg in args:
        if tacc(tacc(arg, "type"), "kind") not in {"int", "float"}:
            lo.fail(node, "PS1003", "pyscriptc_ndarray.linspace arguments are numbers")
    call_args = [{"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span}, *args]
    return lo._abi_call("pyscriptc_ndarray", "linspace", call_args, _nd_type(dtype), "ps_nd_linspace", span)


def _fromlist(lo: Any, node: ast.Call, span: dict[str, Any]) -> dict[str, Any]:
    """`fromlist(data, dtype)`: a new array from a flat list of numbers.
    The dtype keyword is optional and defaults to float64."""
    dtype = "float64"
    args_nodes = list(node.args)
    for keyword in node.keywords:
        if keyword.arg == "dtype":
            dtype = _dtype_arg(lo, node, keyword.value, dtype)
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.fromlist keyword {keyword.arg} is not lowered")
    if not args_nodes:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.fromlist expects a list")
    if len(args_nodes) > 2:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.fromlist expects (data, dtype)")
    if len(args_nodes) == 2:
        dtype = _dtype_arg(lo, node, args_nodes[1], dtype)
    data = lo._expr(args_nodes[0])
    if tacc(tacc(data, "type"), "kind") != "list" or tacc(tacc(tacc(data, "type"), "elem"), "kind") not in {
        "int",
        "float",
    }:
        lo.fail(node, "PS1003", "pyscriptc_ndarray.fromlist data is a flat list of numbers")
    is_int = tacc(tacc(tacc(data, "type"), "elem"), "kind") == "int"
    args = [
        {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span},
        data,
        {"kind": "const", "value": "1" if is_int else "0", "type": {"kind": "int"}, "span": span},
    ]
    return lo._abi_call("pyscriptc_ndarray", "fromlist", args, _nd_type(dtype), "ps_nd_from_seq", span)


def _pair(lo: Any, node: ast.Call, span: dict[str, Any], what: str, symbol: str) -> dict[str, Any]:
    """`concatenate(a, b)` and `stack(a, b)`: numpy's spelling is a list of
    the arrays, so the list form lowers (two arrays: the runtime's shape),
    and the direct two-array form lowers too. The arrays need one dtype and
    matching trailing shapes (checked at runtime)."""
    if len(node.args) != 1 or node.keywords:
        return _pair_direct(lo, node, span, what, symbol)
    arg = node.args[0]
    if not isinstance(arg, ast.List) or len(arg.elts) != 2:
        return _pair_direct(lo, node, span, what, symbol)
    left = lo._expr(arg.elts[0])
    right = lo._expr(arg.elts[1])
    if not _is_nd(tacc(left, "type")) or not _is_nd(tacc(right, "type")):
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{what} arguments are arrays")
    if _dtype_of(tacc(left, "type")) != _dtype_of(tacc(right, "type")):
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{what} arrays have different dtypes")
    out = (
        tacc(left, "type")
        if what == "concatenate"
        else _nd_type(_dtype_of(tacc(left, "type")), _ndim_of(tacc(left, "type")) + 1)
    )
    return lo._abi_call("pyscriptc_ndarray", what, [left, right], out, symbol, span)


def _pair_direct(lo: Any, node: ast.Call, span: dict[str, Any], what: str, symbol: str) -> dict[str, Any]:
    """`concatenate(a, b)` and `stack(a, b)` in the direct two-array form."""
    if len(node.args) != 2 or node.keywords:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{what} expects a list of two arrays")
    left = lo._expr(node.args[0])
    right = lo._expr(node.args[1])
    if not _is_nd(tacc(left, "type")) or not _is_nd(tacc(right, "type")):
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{what} arguments are arrays")
    if _dtype_of(tacc(left, "type")) != _dtype_of(tacc(right, "type")):
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{what} arrays have different dtypes")
    out = (
        tacc(left, "type")
        if what == "concatenate"
        else _nd_type(_dtype_of(tacc(left, "type")), _ndim_of(tacc(left, "type")) + 1)
    )
    return lo._abi_call("pyscriptc_ndarray", what, [left, right], out, symbol, span)


# ---------------------------------------------------------------------
# the method surface
# ---------------------------------------------------------------------


def _ndarray_method(
    lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any], attr: str
) -> dict[str, Any] | None:
    """The ndarray method calls, or None when `attr` is not a method.

    The caller (lower._calls) routes the receiver's method call here before
    the class-method table; the return is the same shape `_synth_call`
    produces.
    """
    if attr not in _METHODS:
        return None
    return _method(lo, node, span, recv, attr)


# The method names of the subset. A name outside this set fences.
_METHODS = frozenset(
    {
        "sum",
        "prod",
        "min",
        "max",
        "mean",
        "std",
        "var",
        "argmin",
        "argmax",
        "copy",
        "ravel",
        "transpose",
        "reshape",
        "astype",
        "tolist",
        "tobytes",
        "argsort",
        "cumsum",
        "cumprod",
        "all",
        "any",
    }
)


def _method(lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any], attr: str) -> dict[str, Any]:
    """The ndarray method calls."""
    dtype = _dtype_of(tacc(recv, "type"))
    if attr in {"sum", "min", "max", "mean", "std", "var", "prod"}:
        return _reduce(lo, node, span, recv, attr, dtype)
    if attr in {"all", "any"}:
        if node.args or node.keywords:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} lowers the whole-array form only")
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], {"kind": "bool"}, f"ps_nd_{attr}", span)
    if attr in {"argmin", "argmax"}:
        return _arg_reduce(lo, node, span, recv, attr)
    if attr == "copy":
        _no_arguments(lo, node, attr)
        return lo._abi_call("pyscriptc_ndarray", "copy", [recv], tacc(recv, "type"), "ps_nd_copy", span)
    if attr == "argsort":
        _no_arguments(lo, node, attr)
        out = _nd_type("int64", 1)
        return lo._abi_call("pyscriptc_ndarray", "argsort", [recv], out, "ps_nd_argsort", span)
    if attr in {"cumsum", "cumprod"}:
        _no_arguments(lo, node, attr)
        scan_dtype = "int64" if dtype in {"int32", "int64"} else dtype
        out = _nd_type(scan_dtype, 1)
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], out, f"ps_nd_{attr}", span)
    if attr == "ravel":
        _no_arguments(lo, node, attr)
        out = _nd_type(dtype, 1)
        return lo._abi_call("pyscriptc_ndarray", "ravel", [recv], out, "ps_nd_ravel", span)
    if attr == "transpose":
        # The transpose is lowered for a 1-D or a 2-D array; the rank is
        # unchanged. The `axes` keyword numpy takes is outside the subset.
        _no_arguments(lo, node, attr)
        return lo._abi_call(
            "pyscriptc_ndarray",
            "transpose",
            [recv],
            _nd_type(dtype, _ndim_of(tacc(recv, "type"))),
            "ps_nd_transpose",
            span,
        )
    if attr == "reshape":
        return _reshape(lo, node, span, recv, dtype)
    if attr == "astype":
        return _astype(lo, node, span, recv)
    if attr == "tolist":
        return _tolist(lo, node, span, recv, dtype)
    if attr == "tobytes":
        _no_arguments(lo, node, attr)
        return lo._abi_call("pyscriptc_ndarray", "tobytes", [recv], {"kind": "bytes"}, "ps_nd_tobytes", span)
    return None


def _no_arguments(lo: Any, node: ast.Call, attr: str) -> None:
    """A method of the subset that takes no argument: an argument or a
    keyword is outside the subset and fences, never ignored silently."""
    if node.args:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes no arguments")
    for keyword in node.keywords:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} keyword {keyword.arg} is not lowered")


def _reduce(
    lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any], attr: str, dtype: str
) -> dict[str, Any]:
    """`sum`/`min`/`max`/`mean`/`std`/`var` over the whole array, or over
    one axis. The result of a whole-array reduction is a 0-d array; the
    result of an axis reduction drops the axis.

    The reduction's result dtype follows numpy: `sum` widens the integer
    dtypes to int64, `mean`/`var`/`std` float the integer dtypes, and
    `min`/`max` keep the array's dtype. The runtime computes the value; the
    lowering names the result type so the emitter reads the right one."""
    axis = None
    args_nodes = list(node.args)
    if len(args_nodes) > 1:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes at most one axis")
    for keyword in node.keywords:
        if keyword.arg == "axis":
            axis = lo._expr(keyword.value)
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} keyword {keyword.arg} is not lowered")
    if len(args_nodes) == 1:
        if axis is not None:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes the axis once")
        axis = lo._expr(args_nodes[0])
    if axis is None:
        args = [
            recv,
            {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
            {"kind": "const", "value": "0", "type": {"kind": "int"}, "span": span},
        ]
    else:
        if tacc(tacc(axis, "type"), "kind") != "int":
            lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} axis is an int")
        args = [recv, axis, {"kind": "const", "value": "1", "type": {"kind": "int"}, "span": span}]
    # The result type is the scalar the whole-array reduction produces, or
    # the array of the remaining dimension when an axis drops. The runtime
    # computes the value; the emitter reads the number only when the
    # lowering named a scalar.
    scalar: dict[str, Any]
    if attr in {"sum", "prod"}:
        scalar = {"kind": "int"} if dtype in {"int32", "int64"} else {"kind": "float"}
    elif attr in {"mean", "std", "var"}:
        scalar = {"kind": "float"}
    else:
        scalar = {"kind": "int"} if dtype in {"int32", "int64"} else {"kind": "float"}
    out: dict[str, Any]
    if axis is None:
        out = scalar
    else:
        if _ndim_of(tacc(recv, "type")) < 2:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} axis needs an array of two dimensions or more")
        if attr in {"mean", "std", "var"}:
            reduce_dtype = "float64"
        elif attr in {"sum", "prod"} and dtype in {"int32", "int64"}:
            reduce_dtype = "int64"
        else:
            reduce_dtype = dtype
        out = _nd_type(reduce_dtype, _ndim_of(tacc(recv, "type")) - 1)
    return lo._abi_call("pyscriptc_ndarray", attr, args, out, f"ps_nd_{attr}", span)


def _arg_reduce(lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any], attr: str) -> dict[str, Any]:
    """`argmin` / `argmax`: the index of the extreme.

    The whole-array form answers the flat index, the way numpy reads it
    for an array with no axis. The axis form answers the index along
    that axis (numpy reads `a.argmax(axis=0)` as the index into the
    first axis, not the flat index), and the result is an int64 array
    whose shape is the receiver's shape without the reduced axis."""
    axis = None
    args_nodes = list(node.args)
    if len(args_nodes) > 1:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes at most one axis")
    for keyword in node.keywords:
        if keyword.arg == "axis":
            if axis is not None:
                lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes the axis once")
            axis = lo._expr(keyword.value)
        else:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} keyword {keyword.arg} is not lowered")
    if len(args_nodes) == 1:
        if axis is not None:
            lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} takes the axis once")
        axis = lo._expr(args_nodes[0])
    if axis is None:
        return lo._abi_call("pyscriptc_ndarray", attr, [recv], {"kind": "int"}, f"ps_nd_{attr}", span)
    if tacc(tacc(axis, "type"), "kind") != "int":
        lo.fail(node, "PS1003", f"pyscriptc_ndarray.{attr} axis is an int")
    if _ndim_of(tacc(recv, "type")) < 2:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.{attr} axis needs an array of two dimensions or more")
    out = _nd_type("int64", _ndim_of(tacc(recv, "type")) - 1)
    return lo._abi_call("pyscriptc_ndarray", f"{attr}_axis", [recv, axis], out, f"ps_nd_{attr}_axis", span)


def _reshape(lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any], dtype: str) -> dict[str, Any]:
    """`reshape(shape...)`: the same count under new extents."""
    for keyword in node.keywords:
        lo.fail(node, "PS2003", f"pyscriptc_ndarray.reshape keyword {keyword.arg} is not lowered")
    if len(node.args) == 1 and isinstance(node.args[0], ast.List):
        dims = [lo._expr(elt) for elt in node.args[0].elts]
    else:
        dims = [lo._expr(arg) for arg in node.args]
    if not dims:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.reshape needs a shape")
    if len(dims) > 4:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.reshape lowers up to 4 dimensions")
    for dim in dims:
        if tacc(tacc(dim, "type"), "kind") != "int":
            lo.fail(node, "PS1003", "pyscriptc_ndarray.reshape shape is a list of ints")
    args = [recv, {"kind": "const", "value": str(len(dims)), "type": {"kind": "int"}, "span": span}, *dims]
    # The arg count is the contract (the array, the ndim, one arg per
    # extent); see `_filled`. The result's rank is the new one.
    out = _nd_type(dtype, len(dims))
    return lo._abi_call("pyscriptc_ndarray", "reshape", args, out, "ps_nd_reshape", span)


def _astype(lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any]) -> dict[str, Any]:
    """`astype(dtype)`: the values under a new dtype."""
    if len(node.args) != 1 or node.keywords:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.astype expects one dtype")
    dtype = _dtype_arg(lo, node, node.args[0], "float64")
    args = [recv, {"kind": "const", "value": str(_DTYPES[dtype]), "type": {"kind": "int"}, "span": span}]
    # The cast changes the dtype, not the rank: the result keeps the
    # receiver's shape.
    return lo._abi_call(
        "pyscriptc_ndarray", "astype", args, _nd_type(dtype, _ndim_of(tacc(recv, "type"))), "ps_nd_astype", span
    )


def _tolist(lo: Any, node: ast.Call, span: dict[str, Any], recv: dict[str, Any], dtype: str) -> dict[str, Any]:
    """`tolist()`: the nested list of Python values. The element type rides
    on the array's dtype."""
    if node.args or node.keywords:
        lo.fail(node, "PS2003", "pyscriptc_ndarray.tolist takes no arguments")
    elem: dict[str, Any]
    if dtype in {"int32", "int64"}:
        elem = {"kind": "int"}
    elif dtype == "bool":
        elem = {"kind": "bool"}
    else:
        elem = {"kind": "float"}
    out: dict[str, Any] = elem
    for _ in range(max(1, _ndim_of(tacc(recv, "type")))):
        out = {"kind": "list", "elem": out}
    return lo._abi_call("pyscriptc_ndarray", "tolist", [recv], out, "ps_nd_tolist", span)
