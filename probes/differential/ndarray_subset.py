# SPDX-License-Identifier: Apache-2.0
"""The pyscriptc_ndarray M1 subset against real numpy (issue #496, M1).

The pack mirrors numpy's semantics on a closed subset but is reached only
through its own import name: `import numpy` is not redirected onto it.
This probe is spelled in the pack's own vocabulary, so it runs unchanged
under the pinned CPython (against real numpy, through the `numpy` import
name) and unchanged under the compiled program (against the
pyscriptc-ndarray pack, through the `pyscriptc_ndarray` import name).
The lane byte-compares stdout, stderr and the exit code.

Every line below is inside the closed M1 subset: the creation ops, the
elementwise arithmetic between two arrays and between an array and a
scalar, the comparisons, the whole-array reductions, reshape, the
concatenate/stack pair and the list conversion. The float formatting of
`tolist()` is part of the comparison, so a repr difference fails the
lane.
"""

import pyscriptc_ndarray as np

a = np.array("float64", [1.0, 2.0, 3.0, 4.0])
print(a.tolist())
print((a + a).tolist())
print((a * 2).tolist())
print((a / 2).tolist())
print((a > 2).tolist())
print(a.sum(), a.min(), a.max(), a.mean(), a.argmax())
print(a.reshape([2, 2]).tolist())
print(np.zeros([2, 3], dtype="int32").tolist())
print(np.arange(0, 10, 3).tolist())
print(np.linspace(0.0, 1.0, 3).tolist())
print(np.full([2, 2], 3.5).tolist())
print(np.concatenate([a, np.array("float64", [5.0])]).tolist())
print(np.stack([a, a]).tolist())
# The axis form of the reductions and of argmax: the index along the
# axis, and a negative axis counted from the end.
m = np.arange(0, 6).reshape([2, 3])
print(m.argmax(axis=0).tolist())
print(m.argmin(axis=1).tolist())
print(m.sum(axis=-1).tolist())

# The elementwise unary tier: the float family promotes int to float64 and
# keeps float32 in float32, the preserving family keeps the dtype. exp is
# deliberate absent: the compiler-rt libm override of issue #2104 moves
# exp(1.0) by one ulp against the glibc oracle, so an exp line can only
# join this probe when that lane lands; float32 sin is out for the same
# reason.
u = np.array("float64", [0.5, 2.0, 3.7, 100.0])
print(np.sqrt(u).tolist())
print(np.log(u).tolist())
print(np.sin(u).tolist())
print(np.cos(u).tolist())
print(np.tan(u).tolist())
print(np.abs(u).tolist())
print(np.floor(u).tolist())
print(np.round(u).tolist())
print(np.sign(u).tolist())
ui = np.array("int64", [-5, 0, 3])
print(np.abs(ui).tolist())
print(np.sign(ui).tolist())
print(np.sqrt(ui).dtype)
print(np.sqrt(np.array("float32", [1.0, 4.0])).dtype)
print(np.floor(np.array("float32", [0.5, 2.5])).tolist())

# matmul: the 2-D product over `@` and the module form. The integer
# product is bit-exact against any accumulation order (modular arithmetic
# is a ring); the float case uses exactly-representable values, the one
# shape where numpy's BLAS ordering cannot diverge from the naive order
# the runtime takes.
mm = np.array("int32", [1, 2, 3, 4]).reshape([2, 2])
nn = np.array("int32", [5, 6, 7, 8]).reshape([2, 2])
print((mm @ nn).tolist())
print(np.matmul(mm, nn).dtype)
print((mm @ np.array("int64", [1, 2, 3, 4]).reshape([2, 2])).dtype)
mf = np.array("float64", [0.5, 0.25, 1.5, 2.5]).reshape([2, 2])
nf = np.array("float64", [2.0, 4.0, 0.5, 0.25]).reshape([2, 2])
print((mf @ nf).tolist())
mf32 = np.array("float32", [0.5, 0.25, 1.5, 2.5]).reshape([2, 2])
nf32 = np.array("float32", [2.0, 4.0, 0.5, 0.25]).reshape([2, 2])
print((mf32 @ nf32).tolist())

# where: the three-array selection. The dtype lattice rides the
# multiplication promotion table; the big int64 proves the picked side
# converts, never the unpicked.
wc = np.array("int32", [1, 0, 1])
wx = np.array("int32", [1, 2, 3])
wy = np.array("int32", [10, 20, 30])
print(np.where(wc, wx, wy).tolist())
print(
    np.where(
        np.array("int32", [2, 1]) > 1, np.array("int64", [9007199254740993, 2]), np.array("int64", [5, 6])
    ).tolist()
)

# sort/argsort over distinct values: the sorted values are a byte-exact
# contract; the permutation of ties is implementation-defined on both
# sides, so this probe pins distinct values only.
sa = np.array("int32", [3, 1, 2, -5, 100])
print(np.sort(sa).tolist())
print(np.argsort(sa).tolist())
print(np.sort(np.array("float64", [3.5, -1.5, 2.25, 0.5])).tolist())
print(np.argsort(np.array("int64", [9007199254740993, -5, 0])).tolist())

# cumsum/cumprod: a scan's order is fixed by definition, so these are
# exact against the oracle in every dtype - the float32 absorption
# rounding and the int64 widening both pin.
ca = np.array("int32", [1, 2, 3, 4])
print(np.cumsum(ca).tolist())
print(np.cumprod(ca).tolist())
print(np.cumsum(np.array("float32", [100000000.0, 1.0, 1.0])).tolist())
print(np.cumsum(np.array("float64", [0.1, 0.2, 0.3])).tolist())

# The unconditionally exact batch: negative/positive/square wrap in the
# array's own width, maximum/minimum propagate nan - no libm, no
# accumulation ordering.
ea = np.array("int32", [3, -2, 0])
print(np.negative(ea).tolist())
print(np.square(np.array("int32", [2147483647, -2147483648])).tolist())
print(np.maximum(np.array("int32", [1, 5, 3]), np.array("int32", [2, 4, 6])).tolist())
print(np.minimum(np.array("float64", [1.5, 2.5]), np.array("float64", [2.5, 1.5])).tolist())

# The finite predicates: pure bit tests, exact unconditionally.
plg = np.log(np.array("float64", [-1.0, 1.0, 2.0]))
print(np.isnan(plg).tolist())
print(np.isfinite(plg).tolist())
print(np.isnan(np.array("int32", [1, 2])).tolist())

# copysign/signbit/reciprocal: bit operations and single roundings,
# exact unconditionally - including the integer reciprocal of zero,
# numpy's width minimum.
print(np.copysign(np.array("float64", [1.5, -2.5]), np.array("float64", [-1.0, 1.0])).tolist())
print(np.signbit(np.array("float64", [-1.0, 0.0, -0.0, 1.0])).tolist())
print(np.reciprocal(np.array("int32", [1, -1, 2, 0, -3])).tolist())
print(np.reciprocal(np.array("float64", [2.0, 4.0])).tolist())

# clip: comparisons only, exact - including the weak-scalar promotion
# rule (float bounds upcast an integer array but not a float32 one).
print(np.clip(np.array("int32", [-5, 1, 9, 2]), 0, 4).tolist())
print(np.clip(np.array("int32", [-5, 1, 9, 2]), 0.5, 2).dtype)
print(np.clip(np.array("float32", [1.5, 5.0]), 0.5, 2.5).dtype)

# all/any: the truth reduction - nan counts as true, being nonzero.
pb = np.array("float64", [1.0, 2.0]) > np.array("float64", [0.5, 3.0])
print(pb.all())
print(np.any(pb))
print(np.log(np.array("float64", [-1.0, 1.0])).any())

# The inverse-trig/hyperbolic/cbrt/exp2 tier: byte-exact against numpy
# across both widths. tanh is absent for the same reason as exp: the
# compiler-rt libm override costs it one ulp (issue #2104).
px = np.array("float64", [0.5, 1.5, 2.25, -0.75, 0.1, 3.7])
print(np.asin(np.array("float64", [0.5, -0.5, 0.999])).tolist())
print(np.atan(px).tolist())
print(np.sinh(px).tolist())
print(np.cbrt(px).tolist())
print(np.exp2(px).tolist())

# pow/atan2/hypot: integer exponents wrap in the width (exact, the order
# is fixed); the float forms are libm's and glibc is the oracle on both
# sides for these.
print(np.pow(np.array("int32", [2, 3, 5]), np.array("int32", [3, 2, 0])).tolist())
print(np.pow(np.array("int32", [10]), np.array("int32", [10])).tolist())
print(np.atan2(np.array("float64", [1.5, 2.25]), np.array("float64", [-0.5, 0.999])).tolist())
print(np.hypot(np.array("int32", [3, 4]), np.array("int32", [4, 3])).tolist())

# The logical and bitwise families: bit-level operations, exact
# unconditionally - the shift replicates the sign bit, a count outside
# the width answers zero.
print(np.bitwise_and(np.array("int32", [1, 0, 5, -1]), np.array("int32", [1, 1, 3, 1])).tolist())
print(np.right_shift(np.array("int32", [16, -16]), np.array("int32", [2, 2])).tolist())
print(np.left_shift(np.array("int32", [1]), np.array("int32", [32])).tolist())
print(np.logical_not(np.array("float64", [0.0, 1.5])).tolist())

# The operator spellings: the mask-composition idiom keeps the bool
# dtype, `**` is pow, `~mask` is the logical not of a bool array.
pa = np.array("float64", [1.0, 2.0, 3.0, 4.0])
pmask = (pa > np.array("float64", [1.5, 1.5, 1.5, 1.5])) & (pa < np.array("float64", [3.5, 3.5, 3.5, 3.5]))
print(pmask.tolist())
print(pmask.dtype)
pi = np.array("int32", [1, 0, 5, -1])
pj = np.array("int32", [1, 1, 3, 1])
print((pi & pj).tolist())
print((pi**pj).tolist())
print((~pmask).tolist())

# nan_to_num and the angle conversions: comparisons and constants, or a
# single multiplication rounding - exact unconditionally.
pinf = np.array("float64", [1.0, -1.0]) / np.array("float64", [0.0, 0.0])
print(np.nan_to_num(pinf).tolist())
print(np.deg2rad(np.array("float64", [180.0, 90.0])).tolist())
print(np.deg2rad(np.array("float32", [180.0])).tolist())

# The scalar exponent: integer exponents wrap in the width, the float
# scalar lifts an integer array to float64 - and x ** 2 is the idiom.
pi2 = np.array("int32", [1, 2, 3])
print((pi2**2).tolist())
print((np.array("int32", [3]) ** 20).tolist())
print((pi2**2.5).tolist())
print((np.array("float64", [1.5, 2.0]) ** 0.5).tolist())

# --- broadcasting ---
# The elementwise pairs broadcast the numpy way: shapes align from the
# right, a dim of one replicates along it, the smaller rank left-pads
# with ones, the output rank is the larger input rank. The runtime
# materializes the replication before the flat loop, so every binary op
# (arithmetic, comparison, the float and bitwise families, where) shares
# the one rule.
_b_a = np.array("int32", [1, 0, 5, -1])
_b_j = np.array("int32", [3])
print((_b_a + _b_j).tolist())
print((_b_j + _b_a).tolist())
_b_m2 = np.array("float64", [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape([2, 3])
_b_row = np.array("float64", [10.0, 20.0, 30.0])
print((_b_m2 + _b_row).tolist())
print((_b_row + _b_m2).tolist())
_b_col = np.array("float64", [100.0, 200.0]).reshape([2, 1])
print((_b_m2 + _b_col).tolist())
print((_b_col + _b_row).tolist())
print(np.where(_b_m2 > np.array("float64", [2.5]), _b_m2, _b_row).tolist())
print(np.maximum(_b_m2, _b_row).tolist())
print((_b_m2 ** np.array("int32", [2])).tolist())
print((_b_m2 > _b_row).tolist())
print(np.bitwise_and(_b_a, np.array("int32", [1])).tolist())
print(np.copysign(_b_m2, _b_col).tolist())

# --- misc exact remainder ---
# ldexp and nextafter are bit manipulation - exact in any libm; gcd/lcm
# ride the width's two's-complement wrap with the sign-normalized gcd.
print(np.ldexp(np.array("float64", [1.5, 0.1]), np.array("int32", [2, -1])).tolist())
print(np.ldexp(np.array("float32", [1.5, 0.1]), np.array("int32", [2, -1])).tolist())
print(np.nextafter(np.array("float64", [1.0, 0.0]), np.array("float64", [2.0, -1.0])).tolist())
print(np.gcd(np.array("int32", [12, 7, -12]), np.array("int32", [18, 0, 18])).tolist())
print(np.lcm(np.array("int64", [4, 7]), np.array("int64", [6, 0])).tolist())

# --- where scalar forms ---
# A Python scalar in a value position rides the weak promotion: the int
# scalar keeps the array dtype, the float scalar lifts an integer array
# to float64 but keeps a float array's width.
_ws_m = np.array("float64", [1.0, 2.0, 3.0]) > np.array("float64", [1.5])
print(np.where(_ws_m, np.array("float64", [1.5, 2.5, 3.5]), 0).tolist())
print(np.where(_ws_m, np.array("int32", [1, 2, 3]), 0).tolist())
print(np.where(_ws_m, np.array("int32", [1, 2, 3]), 0.5).tolist())
print(np.where(_ws_m, 7, np.array("int64", [1, 2, 3])).tolist())

# --- fmod family ---
# fmod is the truncated remainder where mod floors; fmax/fmin ignore
# the nan that maximum/minimum propagate; heaviside answers float64.
print(np.fmod(np.array("float64", [-7.5, 7.5]), np.array("float64", [2.0, -2.0])).tolist())
print(np.fmod(np.array("int32", [-7, 7]), np.array("int32", [2, -2])).tolist())
print(np.fmax(np.array("float64", [1.0, 1.0]), np.array("float64", [0.5, 2.0])).tolist())
print(np.heaviside(np.array("float64", [-1.0, 0.0, 1.0]), np.array("float64", [0.5, 0.5, 0.5])).tolist())

# --- scalar forms across the binaries ---
# np.maximum(x, 0) reads the Python scalar the way the operator
# spellings do: int keeps the array dtype, float lifts an integer array
# but keeps a float width. The ldexp exponent scalar is always integer.
print(np.maximum(np.array("int32", [1, -2, 3]), 0).tolist())
print(np.minimum(np.array("int32", [1, 2]), 0.5).tolist())
print(np.ldexp(np.array("float64", [1.5, 0.1]), 2).tolist())
print(np.gcd(np.array("int32", [12, 7]), 18).tolist())
print(np.bitwise_and(np.array("int32", [7, 8]), 3).tolist())
print(np.maximum(2, np.array("int32", [1, 5])).tolist())

# --- matmul vector forms ---
# The vector on the right reads as the column, the vector on the left
# as the row, the answer drops the promoted dim.
_mv_m = np.array("float64", [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]).reshape([2, 3])
_mv_v = np.array("float64", [1.0, 2.0, 3.0])
_mv_w = np.array("float64", [1.0, 2.0])
print((_mv_m @ _mv_v).tolist())
print((_mv_w @ _mv_m).tolist())
print((np.array("int32", [1, 2, 3, 4, 5, 6]).reshape([2, 3]) @ np.array("int32", [1, 2, 3])).tolist())

# --- eye and identity ---
print(np.eye(3).tolist())
print(np.eye(2, 3).tolist())
print(np.eye(3, k=1).tolist())
print(np.identity(2).tolist())

# --- manipulation batch ---
_mm = np.array("int32", [1, 2, 3, 4, 5, 6, 7, 8, 9]).reshape([3, 3])
print(np.diag(_mm).tolist())
print(np.diag(np.array("int32", [1, 2, 3])).tolist())
print(np.trace(_mm))
print(np.triu(_mm).tolist())
print(np.tril(_mm, -1).tolist())
print(np.flip(np.array("int32", [1, 2, 3])).tolist())
print(np.roll(np.array("int32", [1, 2, 3, 4]), 1).tolist())

# --- shape manipulation ---
_sm_a = np.array("int32", [1, 2, 3])
print(np.expand_dims(_sm_a, 0).tolist())
print(np.tile(_sm_a, 2).tolist())
print(np.tile(np.array("int32", [1, 2, 3, 4, 5, 6]).reshape([2, 3]), [2, 2]).tolist())
print(np.repeat(_sm_a, 2).tolist())
print(np.repeat(_sm_a, np.array("int64", [1, 2, 3])).tolist())

# --- prod, take, pad ---
print(np.array("int32", [2, 3, 4]).prod())
print(np.take(np.array("int32", [10, 20, 30]), np.array("int64", [2, 0])).tolist())
print(np.pad(np.array("int32", [1, 2]), [1, 2]).tolist())
print(np.pad(np.array("int32", [1, 2, 3, 4]).reshape([2, 2]), 1).tolist())

# --- concatenate, vstack, hstack ---
print(np.concatenate([np.array("int32", [1, 2, 3]), np.array("int32", [4, 5])]).tolist())
print(np.vstack([np.array("int32", [1, 2, 3]), np.array("int32", [1, 2, 3])]).tolist())
print(np.hstack([np.array("int32", [1, 2, 3]), np.array("int32", [4, 5])]).tolist())

# --- stack ---
print(np.stack([np.array("int32", [1, 2, 3]), np.array("int32", [4, 5, 6])]).tolist())
print(np.stack([np.array("int32", [1, 2]), np.array("int32", [3, 4]), np.array("int32", [5, 6])]).tolist())

# --- tolist full rank ---
print(np.array("int32", [1, 2, 3, 4, 5, 6, 7, 8]).reshape([2, 2, 2]).tolist())

# --- module arithmetic aliases ---
print(np.add(np.array("int32", [10, 20, 30]), np.array("int32", [1, 2, 4])).tolist())
print(np.divide(np.array("int32", [3, 6]), np.array("float32", [1.5, 2.5])).tolist())

# --- split ---
print(np.split(np.array("int32", [1, 2, 3, 4, 5, 6]), 3)[1].tolist())
print(np.split(np.array("int32", [1, 2, 3, 4, 5, 6]), np.array("int64", [2, 5]))[2].tolist())

# --- flatnonzero, count_nonzero ---
print(np.flatnonzero(np.array("int32", [0, 3, 0, 7])).tolist())
print(np.count_nonzero(np.array("int32", [0, 3, 0, 7])))

# --- unique ---
print(np.unique(np.array("int32", [3, 1, 2, 1, 3])).tolist())

# --- dot ---
print(np.dot(np.array("int32", [1, 2, 3]), np.array("int32", [4, 5, 6])))
