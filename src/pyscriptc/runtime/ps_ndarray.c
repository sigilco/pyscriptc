/* The pyscriptc_ndarray runtime (issue #496, M1).
 *
 * An array is a flat, contiguous buffer of fixed-width elements plus the
 * metadata numpy calls a shape. The buffer is the point: the arithmetic
 * below is a C loop over contiguous memory with no per-element box, which
 * is already faster than a CPython list[float] for the arithmetic itself.
 * It is not yet vectorized (M2 rides the IR buffer type, issue #372).
 *
 * This file holds only the arithmetic: the elementwise op loops and the
 * reductions. The buffer representation and everything that touches it
 * (the record, the accessors, the construction and shape entry points)
 * lives in ps_ndbuffer.h, the seam the data-ABI adapters of #63 sit
 * behind (the owner directive of 2026-11-11 on #496).
 *
 * The arithmetic is typed, not double-only: an int32 array adds in int32
 * and wraps like numpy's int32, a float32 array multiplies in float32 and
 * keeps the float32 rounding. The double path is only the float64 case.
 */

#include "ps_ndbuffer.h"

/* ------------------------------------------------------------------ */
/* the elementwise arithmetic                                          */
/* ------------------------------------------------------------------ */

/* The integer arithmetic, done in the array's own width so the int32
   overflow wraps like numpy's int32. */
static int64_t ps_nd_int_op(int64_t op, int64_t a, int64_t b, int64_t width) {
    int64_t r;
    if (width == 4) {
        int32_t x = (int32_t)a;
        int32_t y = (int32_t)b;
        switch (op) {
        case PS_ND_ADD:
            r = (int64_t)(int32_t)(x + y);
            break;
        case PS_ND_SUB:
            r = (int64_t)(int32_t)(x - y);
            break;
        case PS_ND_MUL:
            r = (int64_t)(int32_t)(x * y);
            break;
        case PS_ND_FLOORDIV:
            r = y == 0 ? 0 : (int64_t)(x / y);
            break;
        case PS_ND_MAXIMUM:
            r = (int64_t)(x > y ? x : y);
            break;
        case PS_ND_MINIMUM:
            r = (int64_t)(x < y ? x : y);
            break;
        default:
            r = y == 0 ? 0 : (int64_t)(x % y);
            break;
        }
    } else {
        switch (op) {
        case PS_ND_ADD:
            r = (int64_t)((uint64_t)a + (uint64_t)b);
            break;
        case PS_ND_SUB:
            r = (int64_t)((uint64_t)a - (uint64_t)b);
            break;
        case PS_ND_MUL:
            r = (int64_t)((uint64_t)a * (uint64_t)b);
            break;
        case PS_ND_FLOORDIV:
            r = b == 0 ? 0 : (int64_t)(a / b);
            break;
        case PS_ND_MAXIMUM:
            r = a > b ? a : b;
            break;
        case PS_ND_MINIMUM:
            r = a < b ? a : b;
            break;
        default:
            r = b == 0 ? 0 : (int64_t)(a % b);
            break;
        }
    }
    return r;
}

/* The float arithmetic. A float32 array keeps the float32 rounding: the
   operation happens in float and the result is stored back as float. */
static double ps_nd_float_op(int64_t op, double a, double b, int64_t is32) {
    double r;
    switch (op) {
    case PS_ND_ADD:
        r = a + b;
        break;
    case PS_ND_SUB:
        r = a - b;
        break;
    case PS_ND_MUL:
        r = a * b;
        break;
    case PS_ND_DIV:
        r = a / b;
        break;
    case PS_ND_FLOORDIV:
        r = floor(a / b);
        break;
    case PS_ND_MAXIMUM:
        /* numpy's maximum propagates nan: either nan in, nan out. */
        r = isnan(a) ? a : (isnan(b) ? b : (a > b ? a : b));
        break;
    case PS_ND_MINIMUM:
        r = isnan(a) ? a : (isnan(b) ? b : (a < b ? a : b));
        break;
    default:
        r = fmod(a, b);
        break;
    }
    if (is32) {
        r = (double)(float)r;
    }
    return r;
}

/* Broadcasting, numpy's rule: the shapes align from the right, each dim
   pair matches when equal or when one side is one, and the one side reads
   with stride zero - replicates - along it. The implementation here is
   the materializing one: a side whose shape is not already the output
   shape copies into it, the flat loops downstream running unchanged.
   `ps_nd_broadcast_pair` normalizes the two operands of an elementwise
   binary op; it writes the output rank into `out_ndim` and answers the
   input pointers when no replication is needed, so the common shapes-
   matched case neither copies nor allocates. */
static void ps_nd_shape_strides(const int64_t *shape, int64_t ndim, int64_t *strides) {
    int64_t d;
    int64_t stride = 1;
    for (d = ndim - 1; d >= 0; d--) {
        strides[d] = stride;
        stride *= shape[d];
    }
}

static PsNd *ps_nd_broadcast_copy(const PsNd *a, const int64_t *out_shape, int64_t out_ndim) {
    /* Materialize `a` into the output shape. The input shape left-pads
       with ones; a dim of one reads with stride zero. */
    int64_t pad = out_ndim - a->ndim;
    int64_t in_strides_raw[4];
    int64_t in_strides[4] = {0, 0, 0, 0};
    int64_t idx[4] = {0, 0, 0, 0};
    int64_t count = 1;
    int64_t d;
    int64_t i;
    int64_t src;
    PsNd *out;
    ps_nd_shape_strides(a->shape, a->ndim, in_strides_raw);
    for (d = 0; d < out_ndim; d++) {
        int64_t adim;
        count *= out_shape[d];
        if (d < pad) {
            in_strides[d] = 0;
            continue;
        }
        adim = a->shape[d - pad];
        in_strides[d] = adim == 1 ? 0 : in_strides_raw[d - pad];
    }
    out = ps_nd_alloc(count, ps_nd_width(a->dtype), a->dtype, out_ndim);
    memset(out->shape, 0, sizeof out->shape);
    for (d = 0; d < out_ndim; d++) {
        out->shape[d] = out_shape[d];
    }
    /* The odometer walk: the flat output index decomposes row-major, the
       source offset accumulates the input strides. */
    src = 0;
    for (i = 0; i < count; i++) {
        int64_t width = ps_nd_width(a->dtype);
        memcpy((char *)out->data + i * width, (const char *)a->data + src * width, (size_t)width);
        for (d = out_ndim - 1; d >= 0; d--) {
            idx[d]++;
            src += in_strides[d];
            if (idx[d] < out_shape[d]) {
                break;
            }
            src -= in_strides[d] * out_shape[d];
            idx[d] = 0;
        }
    }
    return out;
}

/* Normalize the two operands of an elementwise binary op to one shape.
   The output rank is the larger input rank; incompatible dims raise the
   broadcast error the way numpy does. The returned pointers borrow the
   inputs when no replication is needed - the caller must not free. */
static void ps_nd_broadcast_pair(
    const PsNd *left, const PsNd *right, const PsNd **out_left, const PsNd **out_right, int64_t *out_ndim
) {
    int64_t ndim = left->ndim > right->ndim ? left->ndim : right->ndim;
    int64_t lpad = ndim - left->ndim;
    int64_t rpad = ndim - right->ndim;
    int64_t out_shape[4] = {1, 1, 1, 1};
    int64_t d;
    int64_t same = 1;
    for (d = 0; d < ndim; d++) {
        int64_t ld = d < lpad ? 1 : left->shape[d - lpad];
        int64_t rd = d < rpad ? 1 : right->shape[d - rpad];
        if (ld != rd && ld != 1 && rd != 1) {
            ps_raise_cstr(PS_VALUE, "operands could not be broadcast together");
        }
        out_shape[d] = ld > rd ? ld : rd;
    }
    /* The shapes-matched fast path: both sides already are the output
       shape, nothing materializes. */
    if (left->ndim == ndim && right->ndim == ndim) {
        for (d = 0; d < ndim; d++) {
            if (left->shape[d] != out_shape[d] || right->shape[d] != out_shape[d]) {
                same = 0;
            }
        }
        if (same) {
            *out_left = left;
            *out_right = right;
            *out_ndim = ndim;
            return;
        }
    }
    /* A side already in the output shape passes through; the other
       materializes. */
    if (left->ndim == ndim) {
        int64_t lmatch = 1;
        for (d = 0; d < ndim; d++) {
            if (left->shape[d] != out_shape[d]) {
                lmatch = 0;
            }
        }
        *out_left = lmatch ? left : ps_nd_broadcast_copy(left, out_shape, ndim);
    } else {
        *out_left = ps_nd_broadcast_copy(left, out_shape, ndim);
    }
    if (right->ndim == ndim) {
        int64_t rmatch = 1;
        for (d = 0; d < ndim; d++) {
            if (right->shape[d] != out_shape[d]) {
                rmatch = 0;
            }
        }
        *out_right = rmatch ? right : ps_nd_broadcast_copy(right, out_shape, ndim);
    } else {
        *out_right = ps_nd_broadcast_copy(right, out_shape, ndim);
    }
    *out_ndim = ndim;
}

/* The elementwise loop over two arrays. The comparison ops produce a bool
   array; the arithmetic ops produce an array of the promoted dtype. */
static PsNd *ps_nd_binop(int64_t op, const PsNd *left_in, const PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int is_cmp = op >= PS_ND_EQ;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    if (is_cmp) {
        out_dtype = PS_ND_BOOL;
    } else {
        out_dtype = ps_nd_result_dtype(op, left->dtype, right->dtype);
    }
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        if (is_cmp) {
            double a = ps_nd_get(left, i);
            double b = ps_nd_get(right, i);
            uint8_t bit;
            switch (op) {
            case PS_ND_EQ:
                bit = a == b ? 1 : 0;
                break;
            case PS_ND_NE:
                bit = a != b ? 1 : 0;
                break;
            case PS_ND_LT:
                bit = a < b ? 1 : 0;
                break;
            case PS_ND_LE:
                bit = a <= b ? 1 : 0;
                break;
            case PS_ND_GT:
                bit = a > b ? 1 : 0;
                break;
            default:
                bit = a >= b ? 1 : 0;
                break;
            }
            ((uint8_t *)out->data)[i] = bit;
            continue;
        }
        if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
            int64_t width = out_dtype == PS_ND_INT32 ? 4 : 8;
            int64_t a = ps_nd_get_i64(left, i);
            int64_t b = ps_nd_get_i64(right, i);
            ps_nd_set_i64(out, i, ps_nd_int_op(op, a, b, width));
        } else {
            double a = ps_nd_get(left, i);
            double b = ps_nd_get(right, i);
            ps_nd_set(out, i, ps_nd_float_op(op, a, b, is32));
        }
    }
    return out;
}

/* The elementwise loop over an array and a scalar. The `is_float` flag is
   numpy's scalar strength: a Python int is weak (the array's dtype wins),
   a Python float lifts an integer array to float64 but keeps float32.
   The true divide floats in every case. */
static PsNd *ps_nd_binop_scalar(int64_t op, const PsNd *left, double scalar, int64_t is_float) {
    int64_t count = left->count;
    int64_t i;
    int is_cmp = op >= PS_ND_EQ;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    if (is_cmp) {
        out_dtype = PS_ND_BOOL;
    } else {
        out_dtype = ps_nd_result_dtype_scalar(op, left->dtype);
        if (is_float && (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64)) {
            /* A Python float with an integer array: the int dtypes lift to
               float64 (numpy: `int32 + 2.5` and `int64 * 1.5` are both
               float64). */
            out_dtype = PS_ND_FLOAT64;
        }
    }
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, left->ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        if (is_cmp) {
            double a = ps_nd_get(left, i);
            uint8_t bit;
            switch (op) {
            case PS_ND_EQ:
                bit = a == scalar ? 1 : 0;
                break;
            case PS_ND_NE:
                bit = a != scalar ? 1 : 0;
                break;
            case PS_ND_LT:
                bit = a < scalar ? 1 : 0;
                break;
            case PS_ND_LE:
                bit = a <= scalar ? 1 : 0;
                break;
            case PS_ND_GT:
                bit = a > scalar ? 1 : 0;
                break;
            default:
                bit = a >= scalar ? 1 : 0;
                break;
            }
            ((uint8_t *)out->data)[i] = bit;
            continue;
        }
        if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
            int64_t width = out_dtype == PS_ND_INT32 ? 4 : 8;
            int64_t a = ps_nd_get_i64(left, i);
            int64_t b = (int64_t)scalar;
            ps_nd_set_i64(out, i, ps_nd_int_op(op, a, b, width));
        } else {
            double a = ps_nd_get(left, i);
            ps_nd_set(out, i, ps_nd_float_op(op, a, scalar, is32));
        }
    }
    return out;
}

/* The public entry points the emitter calls. The array/array and
   array/scalar cases are separate symbols so the emitter picks one
   without a runtime branch. */
PsNd *ps_nd_maximum(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_MAXIMUM, left, right); }
PsNd *ps_nd_minimum(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_MINIMUM, left, right); }
PsNd *ps_nd_add(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_ADD, left, right); }
PsNd *ps_nd_sub(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_SUB, left, right); }
PsNd *ps_nd_mul(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_MUL, left, right); }
PsNd *ps_nd_div(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_DIV, left, right); }
PsNd *ps_nd_floordiv(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_FLOORDIV, left, right); }
PsNd *ps_nd_mod(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_MOD, left, right); }
PsNd *ps_nd_eq(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_EQ, left, right); }
PsNd *ps_nd_ne(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_NE, left, right); }
PsNd *ps_nd_lt(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_LT, left, right); }
PsNd *ps_nd_le(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_LE, left, right); }
PsNd *ps_nd_gt(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_GT, left, right); }
PsNd *ps_nd_ge(PsNd *left, PsNd *right) { return ps_nd_binop(PS_ND_GE, left, right); }

static uint64_t ps_nd_pow_uint(uint64_t base, uint64_t exponent);

/* `pow` with a scalar exponent: the integer arrays multiply in the
   width's wrapping arithmetic - exact, the order fixed - and a negative
   integer exponent raises the way numpy does. The float paths are one
   libm pow per element. The `s` form is the weak integer scalar (the
   array's dtype wins), the `f` form the float scalar. */
static PsNd *ps_nd_pow_scalar(PsNd *a, double e, int64_t is_float_scalar) {
    int64_t count = a->count;
    int64_t i;
    int64_t is_int = a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64;
    int64_t out_dtype = a->dtype;
    PsNd *out;
    if (is_int && is_float_scalar) {
        out_dtype = PS_ND_FLOAT64;
    }
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        int64_t width = out_dtype == PS_ND_INT32 ? 4 : 8;
        int64_t exponent = (int64_t)e;
        if (exponent < 0) {
            ps_raise_cstr(PS_VALUE, "Integers to negative integer powers are not allowed.");
        }
        for (i = 0; i < count; i++) {
            uint64_t r = ps_nd_pow_uint((uint64_t)ps_nd_get_i64(a, i), (uint64_t)exponent);
            if (width == 4) {
                r = (uint64_t)(uint32_t)r;
            }
            ps_nd_set_i64(out, i, (int64_t)r);
        }
    } else {
        int64_t is32 = out_dtype == PS_ND_FLOAT32;
        for (i = 0; i < count; i++) {
            double x = ps_nd_get(a, i);
            double r;
            if (is32) {
                r = (double)powf((float)x, (float)e);
            } else {
                r = pow(x, e);
            }
            ps_nd_set(out, i, r);
        }
    }
    return out;
}

PsNd *ps_nd_pow_s(PsNd *left, double s) { return ps_nd_pow_scalar(left, s, 0); }
PsNd *ps_nd_pow_f(PsNd *left, double s) { return ps_nd_pow_scalar(left, s, 1); }

PsNd *ps_nd_add_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_ADD, left, s, 0); }
PsNd *ps_nd_sub_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_SUB, left, s, 0); }
PsNd *ps_nd_mul_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_MUL, left, s, 0); }
PsNd *ps_nd_div_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_DIV, left, s, 0); }
PsNd *ps_nd_floordiv_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_FLOORDIV, left, s, 0); }
PsNd *ps_nd_mod_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_MOD, left, s, 0); }
PsNd *ps_nd_eq_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_EQ, left, s, 0); }
PsNd *ps_nd_ne_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_NE, left, s, 0); }
PsNd *ps_nd_lt_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_LT, left, s, 0); }
PsNd *ps_nd_le_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_LE, left, s, 0); }
PsNd *ps_nd_gt_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_GT, left, s, 0); }
PsNd *ps_nd_ge_s(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_GE, left, s, 0); }

/* The scalar paths with a Python float. */
PsNd *ps_nd_add_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_ADD, left, s, 1); }
PsNd *ps_nd_sub_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_SUB, left, s, 1); }
PsNd *ps_nd_mul_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_MUL, left, s, 1); }
PsNd *ps_nd_div_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_DIV, left, s, 1); }
PsNd *ps_nd_floordiv_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_FLOORDIV, left, s, 1); }
PsNd *ps_nd_mod_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_MOD, left, s, 1); }
PsNd *ps_nd_eq_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_EQ, left, s, 1); }
PsNd *ps_nd_ne_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_NE, left, s, 1); }
PsNd *ps_nd_lt_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_LT, left, s, 1); }
PsNd *ps_nd_le_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_LE, left, s, 1); }
PsNd *ps_nd_gt_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_GT, left, s, 1); }
PsNd *ps_nd_ge_f(PsNd *left, double s) { return ps_nd_binop_scalar(PS_ND_GE, left, s, 1); }

/* ------------------------------------------------------------------ */
/* the elementwise unary math (the array-api elementwise tier)         */
/* ------------------------------------------------------------------ */

/* One scalar of the float family, computed in the array's own width:
   numpy evaluates a float32 array in float32, so the float path calls
   the float libm spelling directly rather than narrowing a double
   (the narrow of a double rounding is not the float rounding in the
   last ulp). Domain edges follow numpy: no exceptions — sqrt of a
   negative is nan, log of zero is -inf. */
static double ps_nd_unary_float_op(int64_t op, double x, int64_t is32) {
    if (is32) {
        float f = (float)x;
        switch (op) {
        case PS_ND_U_SQRT:
            return (double)sqrtf(f);
        case PS_ND_U_EXP:
            return (double)expf(f);
        case PS_ND_U_EXPM1:
            return (double)expm1f(f);
        case PS_ND_U_LOG:
            return (double)logf(f);
        case PS_ND_U_LOG2:
            return (double)log2f(f);
        case PS_ND_U_LOG10:
            return (double)log10f(f);
        case PS_ND_U_LOG1P:
            return (double)log1pf(f);
        case PS_ND_U_SIN:
            return (double)sinf(f);
        case PS_ND_U_COS:
            return (double)cosf(f);
        case PS_ND_U_TAN:
            return (double)tanf(f);
        case PS_ND_U_ASIN:
            return (double)asinf(f);
        case PS_ND_U_ACOS:
            return (double)acosf(f);
        case PS_ND_U_ATAN:
            return (double)atanf(f);
        case PS_ND_U_SINH:
            return (double)sinhf(f);
        case PS_ND_U_COSH:
            return (double)coshf(f);
        case PS_ND_U_TANH:
            return (double)tanhf(f);
        case PS_ND_U_ASINH:
            return (double)asinhf(f);
        case PS_ND_U_ACOSH:
            return (double)acoshf(f);
        case PS_ND_U_ATANH:
            return (double)atanhf(f);
        case PS_ND_U_CBRT:
            return (double)cbrtf(f);
        default:
            return (double)exp2f(f);
        }
    }
    switch (op) {
    case PS_ND_U_SQRT:
        return sqrt(x);
    case PS_ND_U_EXP:
        return exp(x);
    case PS_ND_U_EXPM1:
        return expm1(x);
    case PS_ND_U_LOG:
        return log(x);
    case PS_ND_U_LOG2:
        return log2(x);
    case PS_ND_U_LOG10:
        return log10(x);
    case PS_ND_U_LOG1P:
        return log1p(x);
    case PS_ND_U_SIN:
        return sin(x);
    case PS_ND_U_COS:
        return cos(x);
    case PS_ND_U_TAN:
        return tan(x);
    case PS_ND_U_ASIN:
        return asin(x);
    case PS_ND_U_ACOS:
        return acos(x);
    case PS_ND_U_ATAN:
        return atan(x);
    case PS_ND_U_SINH:
        return sinh(x);
    case PS_ND_U_COSH:
        return cosh(x);
    case PS_ND_U_TANH:
        return tanh(x);
    case PS_ND_U_ASINH:
        return asinh(x);
    case PS_ND_U_ACOSH:
        return acosh(x);
    case PS_ND_U_ATANH:
        return atanh(x);
    case PS_ND_U_CBRT:
        return cbrt(x);
    default:
        return exp2(x);
    }
}

/* One scalar of the preserving family on a float input. */
static double ps_nd_unary_preserving_float(int64_t op, double x, int64_t is32) {
    if (is32) {
        float f = (float)x;
        switch (op) {
        case PS_ND_U_ABS:
            return (double)fabsf(f);
        case PS_ND_U_SIGN:
            /* numpy's sign of a zero is the positive zero, either sign in. */
            return (double)(isnan(f) ? f : (f > 0.0f ? 1.0f : (f < 0.0f ? -1.0f : 0.0f)));
        case PS_ND_U_FLOOR:
            return (double)floorf(f);
        case PS_ND_U_CEIL:
            return (double)ceilf(f);
        case PS_ND_U_TRUNC:
            return (double)truncf(f);
        case PS_ND_U_NEGATIVE:
            return (double)(-f);
        case PS_ND_U_POSITIVE:
            return (double)f;
        case PS_ND_U_SQUARE:
            return (double)(f * f);
        default:
            /* numpy's round is half-to-even, which is what rint computes
               in the default rounding mode. */
            return (double)rintf(f);
        }
    }
    switch (op) {
    case PS_ND_U_ABS:
        return fabs(x);
    case PS_ND_U_SIGN:
        return isnan(x) ? x : (x > 0.0 ? 1.0 : (x < 0.0 ? -1.0 : 0.0));
    case PS_ND_U_FLOOR:
        return floor(x);
    case PS_ND_U_CEIL:
        return ceil(x);
    case PS_ND_U_TRUNC:
        return trunc(x);
    case PS_ND_U_NEGATIVE:
        return -x;
    case PS_ND_U_POSITIVE:
        return x;
    case PS_ND_U_SQUARE:
        return x * x;
    default:
        return rint(x);
    }
}

/* One scalar of the preserving family on an integer input, computed in
   the array's own width so abs of the minimum wraps like numpy's. floor,
   ceil, trunc and round of an integer are the integer itself. */
static int64_t ps_nd_unary_preserving_int(int64_t op, int64_t x, int64_t width) {
    if (op == PS_ND_U_ABS) {
        if (width == 4) {
            int32_t v = (int32_t)x;
            return (int64_t)(int32_t)(v < 0 ? -v : v);
        }
        return x < 0 ? (int64_t)(0ULL - (uint64_t)x) : x;
    }
    if (op == PS_ND_U_SIGN) {
        return x > 0 ? 1 : (x < 0 ? -1 : 0);
    }
    if (op == PS_ND_U_NEGATIVE) {
        /* The negation wraps in the width: int32's minimum negates to
           itself, the way numpy's int32 does. The unsigned arithmetic
           keeps the wrap defined. */
        if (width == 4) {
            return (int64_t)(int32_t)(0U - (uint32_t)x);
        }
        return (int64_t)(0ULL - (uint64_t)x);
    }
    if (op == PS_ND_U_SQUARE) {
        if (width == 4) {
            uint32_t v = (uint32_t)(int32_t)x;
            return (int64_t)(int32_t)(v * v);
        }
        return (int64_t)((uint64_t)x * (uint64_t)x);
    }
    return x;
}

/* The elementwise unary loop. The float family (sqrt/exp/log/trig)
   produces a float array — float32 for a float32 input, float64 for
   everything else, numpy's promotion. The preserving family (abs/sign/
   floor/ceil/trunc/round) keeps the array's dtype exactly. */
static PsNd *ps_nd_unary(int64_t op, const PsNd *a) {
    int64_t count = a->count;
    int64_t i;
    int is_float_family = op <= PS_ND_U_TAN || op >= PS_ND_U_ASIN;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    if (is_float_family) {
        out_dtype = a->dtype == PS_ND_FLOAT32 ? PS_ND_FLOAT32 : PS_ND_FLOAT64;
    } else {
        out_dtype = a->dtype;
    }
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
            int64_t width = out_dtype == PS_ND_INT32 ? 4 : 8;
            ps_nd_set_i64(out, i, ps_nd_unary_preserving_int(op, ps_nd_get_i64(a, i), width));
        } else if (is_float_family) {
            ps_nd_set(out, i, ps_nd_unary_float_op(op, ps_nd_get(a, i), is32));
        } else {
            ps_nd_set(out, i, ps_nd_unary_preserving_float(op, ps_nd_get(a, i), is32));
        }
    }
    return out;
}

PsNd *ps_nd_sqrt(PsNd *a) { return ps_nd_unary(PS_ND_U_SQRT, a); }
PsNd *ps_nd_asin(PsNd *a) { return ps_nd_unary(PS_ND_U_ASIN, a); }
PsNd *ps_nd_acos(PsNd *a) { return ps_nd_unary(PS_ND_U_ACOS, a); }
PsNd *ps_nd_atan(PsNd *a) { return ps_nd_unary(PS_ND_U_ATAN, a); }
PsNd *ps_nd_sinh(PsNd *a) { return ps_nd_unary(PS_ND_U_SINH, a); }
PsNd *ps_nd_cosh(PsNd *a) { return ps_nd_unary(PS_ND_U_COSH, a); }
PsNd *ps_nd_tanh(PsNd *a) { return ps_nd_unary(PS_ND_U_TANH, a); }
PsNd *ps_nd_asinh(PsNd *a) { return ps_nd_unary(PS_ND_U_ASINH, a); }
PsNd *ps_nd_acosh(PsNd *a) { return ps_nd_unary(PS_ND_U_ACOSH, a); }
PsNd *ps_nd_atanh(PsNd *a) { return ps_nd_unary(PS_ND_U_ATANH, a); }
PsNd *ps_nd_cbrt(PsNd *a) { return ps_nd_unary(PS_ND_U_CBRT, a); }
PsNd *ps_nd_exp2(PsNd *a) { return ps_nd_unary(PS_ND_U_EXP2, a); }
PsNd *ps_nd_exp(PsNd *a) { return ps_nd_unary(PS_ND_U_EXP, a); }
PsNd *ps_nd_expm1(PsNd *a) { return ps_nd_unary(PS_ND_U_EXPM1, a); }
PsNd *ps_nd_log(PsNd *a) { return ps_nd_unary(PS_ND_U_LOG, a); }
PsNd *ps_nd_log2(PsNd *a) { return ps_nd_unary(PS_ND_U_LOG2, a); }
PsNd *ps_nd_log10(PsNd *a) { return ps_nd_unary(PS_ND_U_LOG10, a); }
PsNd *ps_nd_log1p(PsNd *a) { return ps_nd_unary(PS_ND_U_LOG1P, a); }
PsNd *ps_nd_sin(PsNd *a) { return ps_nd_unary(PS_ND_U_SIN, a); }
PsNd *ps_nd_cos(PsNd *a) { return ps_nd_unary(PS_ND_U_COS, a); }
PsNd *ps_nd_tan(PsNd *a) { return ps_nd_unary(PS_ND_U_TAN, a); }
PsNd *ps_nd_abs(PsNd *a) { return ps_nd_unary(PS_ND_U_ABS, a); }
PsNd *ps_nd_sign(PsNd *a) { return ps_nd_unary(PS_ND_U_SIGN, a); }
PsNd *ps_nd_floor(PsNd *a) { return ps_nd_unary(PS_ND_U_FLOOR, a); }
PsNd *ps_nd_ceil(PsNd *a) { return ps_nd_unary(PS_ND_U_CEIL, a); }
PsNd *ps_nd_trunc(PsNd *a) { return ps_nd_unary(PS_ND_U_TRUNC, a); }
PsNd *ps_nd_round(PsNd *a) { return ps_nd_unary(PS_ND_U_ROUND, a); }
PsNd *ps_nd_negative(PsNd *a) { return ps_nd_unary(PS_ND_U_NEGATIVE, a); }
PsNd *ps_nd_positive(PsNd *a) { return ps_nd_unary(PS_ND_U_POSITIVE, a); }
PsNd *ps_nd_square(PsNd *a) { return ps_nd_unary(PS_ND_U_SQUARE, a); }

/* `where(cond, x, y)`: the elementwise selection. The condition reads as
   a boolean the way numpy reads it (nonzero is true); the result dtype
   is the multiplication-table promotion of the two value arrays, and
   the conversion of the unpicked side never happens, so a huge int64 on
   the losing side of a float promotion cannot round. */
PsNd *ps_nd_where(PsNd *cond_in, PsNd *x_in, PsNd *y_in) {
    const PsNd *cond;
    const PsNd *x;
    const PsNd *y;
    const PsNd *tmp;
    int64_t ndim_xy;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    PsNd *out;
    /* The three-way broadcast composes the pairwise one: broadcasting is
       associative, so cond joins the already-joined value shapes. */
    ps_nd_broadcast_pair(x_in, y_in, &x, &y, &ndim_xy);
    ps_nd_broadcast_pair(cond_in, x, &cond, &tmp, &out_ndim);
    if (tmp != x) {
        /* x replicated further against cond's shape; y joins the same
           final shape. */
        x = tmp;
        ps_nd_broadcast_pair(y_in, x, &y, &tmp, &out_ndim);
    }
    count = x->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, x->dtype, y->dtype);
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, x->shape, sizeof out->shape);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        for (i = 0; i < count; i++) {
            int pick = ps_nd_get(cond, i) != 0.0;
            ps_nd_set_i64(out, i, ps_nd_get_i64(pick ? x : y, i));
        }
    } else {
        for (i = 0; i < count; i++) {
            int pick = ps_nd_get(cond, i) != 0.0;
            ps_nd_set(out, i, ps_nd_get(pick ? x : y, i));
        }
    }
    return out;
}

/* ------------------------------------------------------------------ */
/* sort                                                                */
/* ------------------------------------------------------------------ */

/* The comparison numpy's sort answers: ascending, nan past the end,
   negative zero equal to positive zero. qsort is not stable, and neither
   is numpy's default quicksort - the order of equal elements is
   implementation-defined on both sides, so only the sorted values are a
   byte-exact contract, never the permutation of ties. */
static int ps_nd_cmp_i32(const void *pa, const void *pb) {
    int32_t a = *(const int32_t *)pa;
    int32_t b = *(const int32_t *)pb;
    return (a > b) - (a < b);
}

static int ps_nd_cmp_i64(const void *pa, const void *pb) {
    int64_t a = *(const int64_t *)pa;
    int64_t b = *(const int64_t *)pb;
    return (a > b) - (a < b);
}

static int ps_nd_cmp_f32(const void *pa, const void *pb) {
    float a = *(const float *)pa;
    float b = *(const float *)pb;
    if (isnan(a)) {
        return isnan(b) ? 0 : 1;
    }
    if (isnan(b)) {
        return -1;
    }
    return (a > b) - (a < b);
}

static int ps_nd_cmp_f64(const void *pa, const void *pb) {
    double a = *(const double *)pa;
    double b = *(const double *)pb;
    if (isnan(a)) {
        return isnan(b) ? 0 : 1;
    }
    if (isnan(b)) {
        return -1;
    }
    return (a > b) - (a < b);
}

/* `sort` over the flat array: a fresh array of the same dtype and shape,
   the elements ascending. */
PsNd *ps_nd_sort(PsNd *a) {
    PsNd *out = ps_nd_new_like(a, a->dtype);
    memcpy(out->data, a->data, (size_t)a->count * (size_t)ps_nd_width(a->dtype));
    switch (a->dtype) {
    case PS_ND_INT32:
        qsort(out->data, (size_t)a->count, 4, ps_nd_cmp_i32);
        break;
    case PS_ND_INT64:
        qsort(out->data, (size_t)a->count, 8, ps_nd_cmp_i64);
        break;
    case PS_ND_FLOAT32:
        qsort(out->data, (size_t)a->count, 4, ps_nd_cmp_f32);
        break;
    default:
        qsort(out->data, (size_t)a->count, 8, ps_nd_cmp_f64);
        break;
    }
    return out;
}

/* `argsort` over the flat array: the int64 indices that would sort it.
   A bottom-up merge sort, stable - the stability is a deterministic
   answer numpy's unstable quicksort does not give, so ties order by
   position here and by implementation luck there; the tests pin distinct
   values only. The comparison is the sort comparison: nan past the end. */
static int ps_nd_value_less(const PsNd *a, int64_t x, int64_t y) {
    if (a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64) {
        return ps_nd_get_i64(a, x) < ps_nd_get_i64(a, y);
    }
    {
        double fa = ps_nd_get(a, x);
        double fb = ps_nd_get(a, y);
        if (isnan(fa)) {
            return 0;
        }
        if (isnan(fb)) {
            return 1;
        }
        return fa < fb;
    }
}

PsNd *ps_nd_argsort(PsNd *a) {
    int64_t n = a->count;
    int64_t i;
    int64_t width;
    int64_t pos;
    PsNd *out = ps_nd_alloc(n, 8, PS_ND_INT64, 1);
    int64_t *idx = (int64_t *)out->data;
    int64_t *tmp = (int64_t *)ps_alloc((n > 0 ? n : 1) * (int64_t)sizeof(int64_t));
    out->shape[0] = n;
    for (i = 0; i < n; i++) {
        idx[i] = i;
    }
    for (width = 1; width < n; width *= 2) {
        for (pos = 0; pos < n; pos += 2 * width) {
            int64_t left = pos;
            int64_t mid = pos + width < n ? pos + width : n;
            int64_t right = pos + 2 * width < n ? pos + 2 * width : n;
            int64_t x = left;
            int64_t y = mid;
            int64_t t;
            for (t = left; t < right; t++) {
                if (x < mid && (y >= right || !ps_nd_value_less(a, idx[y], idx[x]))) {
                    tmp[t] = idx[x];
                    x++;
                } else {
                    tmp[t] = idx[y];
                    y++;
                }
            }
        }
        memcpy(idx, tmp, (size_t)n * sizeof(int64_t));
    }
    return out;
}

/* `cumsum` / `cumprod` over the flat array: the running total or
   product, in the dtype numpy answers - the integer scans widen to
   int64 like the sum reduction does, the float scans keep the array's
   width. A scan's order is fixed by definition, so the result is exact
   against numpy's in every dtype: the integers wrap in the output
   width (modular arithmetic, order-free), the floats round step by
   step in the one order there is. */
static PsNd *ps_nd_scan(PsNd *a, int is_product) {
    int64_t n = a->count;
    int64_t i;
    int64_t out_dtype;
    PsNd *out;
    if (a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64) {
        out_dtype = PS_ND_INT64;
    } else {
        out_dtype = a->dtype;
    }
    out = ps_nd_alloc(n, ps_nd_width(out_dtype), out_dtype, 1);
    out->shape[0] = n;
    if (out_dtype == PS_ND_INT64) {
        int64_t acc = is_product ? 1 : 0;
        for (i = 0; i < n; i++) {
            if (is_product) {
                acc = (int64_t)((uint64_t)acc * (uint64_t)ps_nd_get_i64(a, i));
            } else {
                acc = (int64_t)((uint64_t)acc + (uint64_t)ps_nd_get_i64(a, i));
            }
            ((int64_t *)out->data)[i] = acc;
        }
    } else if (out_dtype == PS_ND_FLOAT32) {
        float acc = is_product ? 1.0f : 0.0f;
        for (i = 0; i < n; i++) {
            if (is_product) {
                acc = acc * (float)ps_nd_get(a, i);
            } else {
                acc = acc + (float)ps_nd_get(a, i);
            }
            ((float *)out->data)[i] = acc;
        }
    } else {
        double acc = is_product ? 1.0 : 0.0;
        for (i = 0; i < n; i++) {
            if (is_product) {
                acc = acc * ps_nd_get(a, i);
            } else {
                acc = acc + ps_nd_get(a, i);
            }
            ((double *)out->data)[i] = acc;
        }
    }
    return out;
}

PsNd *ps_nd_cumsum(PsNd *a) { return ps_nd_scan(a, 0); }
PsNd *ps_nd_cumprod(PsNd *a) { return ps_nd_scan(a, 1); }

/* `nan_to_num`: the nan and the infinities replaced by zero and the
   width's extrema - comparisons and constants, exact unconditionally.
   The integer arrays pass through unchanged. */
PsNd *ps_nd_nan_to_num(PsNd *a) {
    int64_t count = a->count;
    int64_t i;
    PsNd *out = ps_nd_new_like(a, a->dtype);
    if (a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64 || a->dtype == PS_ND_BOOL) {
        memcpy(out->data, a->data, (size_t)(count * ps_nd_width(a->dtype)));
        return out;
    }
    if (a->dtype == PS_ND_FLOAT32) {
        float hi = 3.4028234663852886e+38f;
        for (i = 0; i < count; i++) {
            float v = ((float *)a->data)[i];
            float r = v;
            if (isnan((double)v)) {
                r = 0.0f;
            } else if (isinf((double)v)) {
                r = v > 0 ? hi : -hi;
            }
            ((float *)out->data)[i] = r;
        }
    } else {
        double hi = 1.7976931348623157e+308;
        for (i = 0; i < count; i++) {
            double v = ((double *)a->data)[i];
            double r = v;
            if (isnan(v)) {
                r = 0.0;
            } else if (isinf(v)) {
                r = v > 0 ? hi : -hi;
            }
            ((double *)out->data)[i] = r;
        }
    }
    return out;
}

/* `deg2rad` / `rad2deg`: one multiplication by the pi conversion
   constant - a single rounding, exact in every case. The integer
   arrays float to float64, the float32 arrays compute in their width. */
static PsNd *ps_nd_angle_scale(PsNd *a, int64_t which) {
    int64_t count = a->count;
    int64_t i;
    int64_t is32 = a->dtype == PS_ND_FLOAT32;
    int64_t out_dtype = is32 ? PS_ND_FLOAT32 : PS_ND_FLOAT64;
    PsNd *out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        double v = ps_nd_get(a, i);
        double r;
        if (is32) {
            float f = (float)v;
            float k = which == 0 ? 0.017453292519943295f : 57.29577951308232f;
            r = (double)(f * k);
        } else {
            double k = which == 0 ? 0.017453292519943295 : 57.29577951308232;
            r = v * k;
        }
        ps_nd_set(out, i, r);
    }
    return out;
}

PsNd *ps_nd_deg2rad(PsNd *a) { return ps_nd_angle_scale(a, 0); }
PsNd *ps_nd_rad2deg(PsNd *a) { return ps_nd_angle_scale(a, 1); }

/* The logical family: truth tests over any dtype - nonzero reads true,
   nan counts, being nonzero - and the result is always a bool array. */
static PsNd *ps_nd_logical_binary(PsNd *left_in, PsNd *right_in, int64_t which) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out = ps_nd_alloc(count, 1, PS_ND_BOOL, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        int64_t a = ps_nd_get(left, i) != 0.0 ? 1 : 0;
        int64_t b = ps_nd_get(right, i) != 0.0 ? 1 : 0;
        int64_t bit;
        if (which == 0) {
            bit = a & b;
        } else if (which == 1) {
            bit = a | b;
        } else {
            bit = a ^ b;
        }
        ((uint8_t *)out->data)[i] = (uint8_t)bit;
    }
    return out;
}

PsNd *ps_nd_logical_and(PsNd *left, PsNd *right) { return ps_nd_logical_binary(left, right, 0); }
PsNd *ps_nd_logical_or(PsNd *left, PsNd *right) { return ps_nd_logical_binary(left, right, 1); }
PsNd *ps_nd_logical_xor(PsNd *left, PsNd *right) { return ps_nd_logical_binary(left, right, 2); }

PsNd *ps_nd_logical_not(PsNd *a) {
    int64_t count = a->count;
    int64_t i;
    PsNd *out = ps_nd_alloc(count, 1, PS_ND_BOOL, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        ((uint8_t *)out->data)[i] = ps_nd_get(a, i) == 0.0 ? 1 : 0;
    }
    return out;
}

/* The bitwise family: integer arrays only, numpy refuses the floats.
   The ops are width-exact bit manipulations. A shift count outside the
   width answers zero, the way numpy's implementation reads it. */
static PsNd *ps_nd_bitwise_binary(PsNd *left_in, PsNd *right_in, int64_t which) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t width;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    if (left->dtype == PS_ND_BOOL && right->dtype == PS_ND_BOOL) {
        /* numpy keeps a bool pair bool: the bitwise op is the logical one
           over the bits. */
        out_dtype = PS_ND_BOOL;
    }
    width = out_dtype == PS_ND_INT32 ? 32 : 64;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        uint64_t a = (uint64_t)ps_nd_get_i64(left, i);
        uint64_t b = (uint64_t)ps_nd_get_i64(right, i);
        uint64_t r = 0;
        if (which == 0) {
            r = a & b;
        } else if (which == 1) {
            r = a | b;
        } else if (which == 2) {
            r = a ^ b;
        } else if (which == 3) {
            if (b < (uint64_t)width && (int64_t)b >= 0) {
                r = a << b;
            }
        } else {
            if (b < (uint64_t)width && (int64_t)b >= 0) {
                /* the arithmetic right shift: the sign bit replicates */
                if (width == 32) {
                    r = (uint64_t)(uint32_t)((int32_t)(uint32_t)a >> (int32_t)b);
                } else {
                    r = (uint64_t)((int64_t)a >> (int64_t)b);
                }
            }
        }
        if (width == 32) {
            r = (uint64_t)(uint32_t)r;
        }
        ps_nd_set_i64(out, i, (int64_t)r);
    }
    return out;
}

PsNd *ps_nd_bitwise_and(PsNd *left, PsNd *right) { return ps_nd_bitwise_binary(left, right, 0); }
PsNd *ps_nd_bitwise_or(PsNd *left, PsNd *right) { return ps_nd_bitwise_binary(left, right, 1); }
PsNd *ps_nd_bitwise_xor(PsNd *left, PsNd *right) { return ps_nd_bitwise_binary(left, right, 2); }
PsNd *ps_nd_left_shift(PsNd *left, PsNd *right) { return ps_nd_bitwise_binary(left, right, 3); }
PsNd *ps_nd_right_shift(PsNd *left, PsNd *right) { return ps_nd_bitwise_binary(left, right, 4); }

PsNd *ps_nd_bitwise_not(PsNd *a) {
    int64_t count = a->count;
    int64_t i;
    int64_t width = a->dtype == PS_ND_INT32 ? 1 : 0;
    PsNd *out = ps_nd_new_like(a, a->dtype);
    for (i = 0; i < count; i++) {
        uint64_t r = ~((uint64_t)ps_nd_get_i64(a, i));
        if (width) {
            r = (uint64_t)(uint32_t)r;
        }
        ps_nd_set_i64(out, i, (int64_t)r);
    }
    return out;
}

/* `pow`: elementwise exponentiation. Integer exponents multiply in the
   width's wrapping arithmetic - exact against numpy in every case since
   the order is fixed - and a negative integer exponent raises the way
   numpy does. The float form is libm's pow, ulp-exact where glibc is
   the oracle on both sides. */
static uint64_t ps_nd_pow_uint(uint64_t base, uint64_t exponent) {
    uint64_t result = 1;
    while (exponent != 0) {
        if (exponent & 1) {
            result *= base;
        }
        base *= base;
        exponent >>= 1;
    }
    return result;
}

/* A count-one array carrying one scalar - the weak-scalar fabrication
   of `where`: numpy reads a Python scalar in a value position as the
   array dtype when it can (weak), so the lowering picks the fabrication
   dtype and broadcasting replicates the cell. */
PsNd *ps_nd_fill1(int64_t dtype, double value) {
    PsNd *out = ps_nd_alloc(1, ps_nd_width(dtype), dtype, 1);
    out->shape[0] = 1;
    if (dtype == PS_ND_INT32 || dtype == PS_ND_INT64 || dtype == PS_ND_BOOL) {
        ps_nd_set_i64(out, 0, (int64_t)value);
    } else {
        ps_nd_set(out, 0, value);
    }
    return out;
}

/* eye - the identity matrix: zeros everywhere bar the diagonal, which
   the k offset shifts. identity is the square case, the same lowering. */
PsNd *ps_nd_eye(int64_t dtype, int64_t n, int64_t m, int64_t k) {
    int64_t count = n * m;
    int64_t i;
    int64_t j;
    int64_t width = ps_nd_width(dtype);
    PsNd *out = ps_nd_alloc(count, width, dtype, 2);
    out->shape[0] = n;
    out->shape[1] = m;
    memset(out->data, 0, (size_t)(count * width));
    for (i = 0; i < n; i++) {
        j = i + k;
        if (j >= 0 && j < m) {
            if (dtype == PS_ND_INT32 || dtype == PS_ND_INT64 || dtype == PS_ND_BOOL) {
                ps_nd_set_i64(out, i * m + j, 1);
            } else {
                ps_nd_set(out, i * m + j, 1.0);
            }
        }
    }
    return out;
}

/* diag - the diagonal in both directions: a 2-D input extracts the
   k-offset diagonal into a 1-D array, a 1-D input creates the square
   matrix with the diagonal set. The created side pads to n + |k|. */
PsNd *ps_nd_diag(PsNd *a, int64_t k) {
    PsNd *out;
    if (a->ndim == 2) {
        int64_t rows = a->shape[0];
        int64_t cols = a->shape[1];
        int64_t count = 0;
        int64_t i;
        int64_t idx = 0;
        for (i = 0; i < rows; i++) {
            int64_t j = i + k;
            if (j >= 0 && j < cols) {
                count++;
            }
        }
        out = ps_nd_alloc(count, ps_nd_width(a->dtype), a->dtype, 1);
        out->shape[0] = count;
        for (i = 0; i < rows; i++) {
            int64_t j = i + k;
            if (j >= 0 && j < cols) {
                int64_t width = ps_nd_width(a->dtype);
                memcpy(
                    (char *)out->data + idx * width,
                    (const char *)a->data + (i * cols + j) * width,
                    (size_t)width
                );
                idx++;
            }
        }
    } else {
        int64_t n = a->shape[0];
        int64_t side = n + (k < 0 ? -k : k);
        int64_t width = ps_nd_width(a->dtype);
        int64_t i;
        out = ps_nd_alloc(side * side, width, a->dtype, 2);
        out->shape[0] = side;
        out->shape[1] = side;
        memset(out->data, 0, (size_t)(side * side * width));
        for (i = 0; i < n; i++) {
            int64_t row = k < 0 ? i - k : i;
            int64_t col = k < 0 ? i : i + k;
            memcpy(
                (char *)out->data + (row * side + col) * width,
                (const char *)a->data + i * width,
                (size_t)width
            );
        }
    }
    return out;
}

/* trace - the sum of the main diagonal, the scalar answer riding the
   sum promotion: integers widen to int64, float32 accumulates in
   float32. The scalar return pair ps_nd_trace/ps_nd_trace_i64 mirrors
   the sum extraction. */
double ps_nd_trace(PsNd *a, int64_t offset) {
    int64_t rows = a->shape[0];
    int64_t cols = a->shape[1];
    int64_t i;
    if (a->dtype == PS_ND_FLOAT32) {
        float acc = 0.0f;
        for (i = 0; i < rows; i++) {
            int64_t j = i + offset;
            if (j >= 0 && j < cols) {
                acc = acc + (float)ps_nd_get(a, i * cols + j);
            }
        }
        return (double)acc;
    }
    {
        double acc = 0.0;
        for (i = 0; i < rows; i++) {
            int64_t j = i + offset;
            if (j >= 0 && j < cols) {
                acc = acc + ps_nd_get(a, i * cols + j);
            }
        }
        return acc;
    }
}

int64_t ps_nd_trace_i64(PsNd *a, int64_t offset) {
    int64_t rows = a->shape[0];
    int64_t cols = a->shape[1];
    int64_t acc = 0;
    int64_t i;
    for (i = 0; i < rows; i++) {
        int64_t j = i + offset;
        if (j >= 0 && j < cols) {
            acc = (int64_t)((uint64_t)acc + (uint64_t)ps_nd_get_i64(a, i * cols + j));
        }
    }
    return acc;
}

/* triu/tril - the triangle masks: positions above (below) the k-offset
   diagonal keep, the rest zero. */
static PsNd *ps_nd_triangle(PsNd *a, int64_t k, int64_t upper) {
    int64_t rows = a->shape[0];
    int64_t cols = a->shape[1];
    int64_t width = ps_nd_width(a->dtype);
    int64_t i;
    int64_t j;
    PsNd *out = ps_nd_alloc(a->count, width, a->dtype, 2);
    out->shape[0] = rows;
    out->shape[1] = cols;
    memset(out->data, 0, (size_t)(a->count * width));
    for (i = 0; i < rows; i++) {
        for (j = 0; j < cols; j++) {
            int keep = upper ? (j >= i + k) : (j <= i + k);
            if (keep) {
                memcpy(
                    (char *)out->data + (i * cols + j) * width,
                    (const char *)a->data + (i * cols + j) * width,
                    (size_t)width
                );
            }
        }
    }
    return out;
}

PsNd *ps_nd_triu(PsNd *a, int64_t k) { return ps_nd_triangle(a, k, 1); }
PsNd *ps_nd_tril(PsNd *a, int64_t k) { return ps_nd_triangle(a, k, 0); }

/* flip - the reversal along every axis, which row-major makes the flat
   reversal. roll - the flat rotation, positive shifting toward the end. */
PsNd *ps_nd_flip(PsNd *a) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t i;
    PsNd *out = ps_nd_alloc(a->count, width, a->dtype, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    for (i = 0; i < a->count; i++) {
        memcpy(
            (char *)out->data + i * width,
            (const char *)a->data + (a->count - 1 - i) * width,
            (size_t)width
        );
    }
    return out;
}

PsNd *ps_nd_roll(PsNd *a, int64_t shift) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t count = a->count;
    int64_t i;
    int64_t s;
    PsNd *out = ps_nd_alloc(count, width, a->dtype, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    if (count == 0) {
        return out;
    }
    s = shift % count;
    if (s < 0) {
        s += count;
    }
    for (i = 0; i < count; i++) {
        int64_t src = (i - s + count) % count;
        memcpy((char *)out->data + i * width, (const char *)a->data + src * width, (size_t)width);
    }
    return out;
}

/* expand_dims - the new axis of one inserted at the position, the data
   flat-identical. squeeze_axis - the dim of one dropped, the same flat
   data; a dim that is not one raises the way numpy does. Both are shape
   bookkeeping only - no element ever moves. */
PsNd *ps_nd_expand_dims(PsNd *a, int64_t axis) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t ndim = a->ndim + 1;
    int64_t d;
    PsNd *out = ps_nd_alloc(a->count, width, a->dtype, ndim);
    if (axis < 0) {
        axis += ndim;
    }
    for (d = 0; d < ndim; d++) {
        if (d < axis) {
            out->shape[d] = a->shape[d];
        } else if (d == axis) {
            out->shape[d] = 1;
        } else {
            out->shape[d] = a->shape[d - 1];
        }
    }
    memcpy(out->data, a->data, (size_t)(a->count * width));
    return out;
}

PsNd *ps_nd_squeeze_axis(PsNd *a, int64_t axis) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t ndim = a->ndim - 1;
    int64_t d;
    PsNd *out;
    if (axis < 0) {
        axis += a->ndim;
    }
    if (axis < 0 || axis >= a->ndim || a->shape[axis] != 1) {
        ps_raise_cstr(PS_VALUE, "cannot select an axis to squeeze out which has size not equal to one");
    }
    out = ps_nd_alloc(a->count, width, a->dtype, ndim);
    for (d = 0; d < ndim; d++) {
        out->shape[d] = d < axis ? a->shape[d] : a->shape[d + 1];
    }
    memcpy(out->data, a->data, (size_t)(a->count * width));
    return out;
}

/* tile - the whole-array replication. The reps array (one entry per
   output dim, the shapes left-padded the numpy way) arrives as the
   count and the entries; the output rank is the larger of the input
   rank and the reps length. The odometer walk maps the output position
   back to the source position modulo the input dims. */
PsNd *ps_nd_tile(PsNd *a, int64_t out_ndim, const int64_t *reps) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t in_shape[4] = {1, 1, 1, 1};
    int64_t in_strides_raw[4];
    int64_t in_strides[4] = {0, 0, 0, 0};
    int64_t out_shape[4] = {1, 1, 1, 1};
    int64_t idx[4] = {0, 0, 0, 0};
    int64_t count = 1;
    int64_t pad = out_ndim - a->ndim;
    int64_t d;
    int64_t i;
    int64_t src;
    PsNd *out;
    ps_nd_shape_strides(a->shape, a->ndim, in_strides_raw);
    for (d = 0; d < out_ndim; d++) {
        int64_t adim = d < pad ? 1 : a->shape[d - pad];
        in_shape[d] = adim;
        out_shape[d] = adim * reps[d];
        count *= out_shape[d];
        in_strides[d] = d < pad ? 0 : in_strides_raw[d - pad];
    }
    out = ps_nd_alloc(count, width, a->dtype, out_ndim);
    for (d = 0; d < 4; d++) {
        out->shape[d] = d < out_ndim ? out_shape[d] : 0;
    }
    {
        int64_t srcpos[4] = {0, 0, 0, 0};
        for (i = 0; i < count; i++) {
            /* The source position within each dim wraps at the input
               extent - the tile boundary - independently per dim; the
               output extents are exact multiples, so the wraps align. */
            src = 0;
            for (d = 0; d < out_ndim; d++) {
                src += srcpos[d] * in_strides[d];
            }
            memcpy((char *)out->data + i * width, (const char *)a->data + src * width, (size_t)width);
            for (d = out_ndim - 1; d >= 0; d--) {
                idx[d]++;
                srcpos[d]++;
                if (srcpos[d] == in_shape[d]) {
                    srcpos[d] = 0;
                }
                if (idx[d] < out_shape[d]) {
                    break;
                }
                idx[d] = 0;
                srcpos[d] = 0;
            }
        }
    }
    return out;
}

/* repeat - the element-wise repetition along the flat order, either a
   uniform count or the per-element counts. */
PsNd *ps_nd_repeat_uniform(PsNd *a, int64_t n) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t count = a->count * n;
    int64_t i;
    int64_t r;
    int64_t idx = 0;
    PsNd *out = ps_nd_alloc(count, width, a->dtype, 1);
    out->shape[0] = count;
    for (i = 0; i < a->count; i++) {
        for (r = 0; r < n; r++) {
            memcpy((char *)out->data + idx * width, (const char *)a->data + i * width, (size_t)width);
            idx++;
        }
    }
    return out;
}

PsNd *ps_nd_repeat_counts(PsNd *a, PsNd *counts) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t count = 0;
    int64_t i;
    int64_t r;
    int64_t idx = 0;
    PsNd *out;
    for (i = 0; i < a->count; i++) {
        count += ps_nd_get_i64(counts, i);
    }
    out = ps_nd_alloc(count, width, a->dtype, 1);
    out->shape[0] = count;
    for (i = 0; i < a->count; i++) {
        int64_t n = ps_nd_get_i64(counts, i);
        for (r = 0; r < n; r++) {
            memcpy((char *)out->data + idx * width, (const char *)a->data + i * width, (size_t)width);
            idx++;
        }
    }
    return out;
}

int64_t ps_nd_reduce_dtype(int64_t dtype);
int64_t ps_nd_axis(const PsNd *a, int64_t axis);

/* prod - the multiplicative reduction over the whole array or one
   axis, the same promotion and accumulation water as sum: integers
   widen to int64, the float widths accumulate in double and narrow. */
PsNd *ps_nd_prod(PsNd *a, int64_t axis, int64_t has_axis) {
    int64_t out_dtype = ps_nd_reduce_dtype(a->dtype);
    int64_t is32 = out_dtype == PS_ND_FLOAT32;
    if (!has_axis) {
        int64_t i;
        PsNd *out = ps_nd_alloc(1, ps_nd_width(out_dtype), out_dtype, 0);
        if (out_dtype == PS_ND_INT64) {
            int64_t total = 1;
            for (i = 0; i < a->count; i++) {
                total = (int64_t)((uint64_t)total * (uint64_t)ps_nd_get_i64(a, i));
            }
            ((int64_t *)out->data)[0] = total;
        } else {
            double total = 1.0;
            for (i = 0; i < a->count; i++) {
                total = total * ps_nd_get(a, i);
            }
            if (is32) {
                total = (double)(float)total;
            }
            if (out_dtype == PS_ND_FLOAT32) {
                ((float *)out->data)[0] = (float)total;
            } else {
                ((double *)out->data)[0] = total;
            }
        }
        return out;
    }
    axis = ps_nd_axis(a, axis);
    {
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t i;
        int64_t j;
        int64_t k;
        int64_t dim = a->shape[axis];
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis + 1; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * inner, ps_nd_width(out_dtype), out_dtype, a->ndim - 1);
        for (i = 0; i < a->ndim; i++) {
            if (i < axis) {
                out->shape[i] = a->shape[i];
            } else if (i > axis) {
                out->shape[i - 1] = a->shape[i];
            }
        }
        for (i = 0; i < outer; i++) {
            for (j = 0; j < inner; j++) {
                if (out_dtype == PS_ND_INT64) {
                    int64_t total = 1;
                    for (k = 0; k < dim; k++) {
                        total = (int64_t)((uint64_t)total * (uint64_t)ps_nd_get_i64(a, (i * dim + k) * inner + j));
                    }
                    ((int64_t *)out->data)[i * inner + j] = total;
                } else {
                    double total = 1.0;
                    for (k = 0; k < dim; k++) {
                        total = total * ps_nd_get(a, (i * dim + k) * inner + j);
                    }
                    if (is32) {
                        total = (double)(float)total;
                    }
                    if (out_dtype == PS_ND_FLOAT32) {
                        ((float *)out->data)[i * inner + j] = (float)total;
                    } else {
                        ((double *)out->data)[i * inner + j] = total;
                    }
                }
            }
        }
        return out;
    }
}

/* take - the index-array selection along the flat order, negative
   indices wrapping the way numpy does. */
PsNd *ps_nd_take(PsNd *a, PsNd *indices) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t i;
    PsNd *out = ps_nd_alloc(indices->count, width, a->dtype, indices->ndim);
    memcpy(out->shape, indices->shape, sizeof out->shape);
    for (i = 0; i < indices->count; i++) {
        int64_t idx = ps_nd_get_i64(indices, i);
        if (idx < 0) {
            idx += a->count;
        }
        memcpy((char *)out->data + i * width, (const char *)a->data + idx * width, (size_t)width);
    }
    return out;
}

/* pad - the constant zero border. The widths arrive one per dim pair
   (before, after) flattened; the output shape grows each dim by both.
   The odometer maps output positions back to source positions, zero
   outside. */
PsNd *ps_nd_pad(PsNd *a, const int64_t *widths) {
    int64_t width = ps_nd_width(a->dtype);
    int64_t ndim = a->ndim;
    int64_t in_strides[4];
    int64_t out_shape[4] = {1, 1, 1, 1};
    int64_t idx[4] = {0, 0, 0, 0};
    int64_t count = 1;
    int64_t d;
    int64_t i;
    int64_t src;
    PsNd *out;
    ps_nd_shape_strides(a->shape, ndim, in_strides);
    for (d = 0; d < ndim; d++) {
        out_shape[d] = a->shape[d] + widths[2 * d] + widths[2 * d + 1];
        count *= out_shape[d];
    }
    out = ps_nd_alloc(count, width, a->dtype, ndim);
    memset(out->data, 0, (size_t)(count * width));
    for (d = 0; d < 4; d++) {
        out->shape[d] = d < ndim ? out_shape[d] : 0;
    }
    src = 0;
    {
        int64_t spos[4] = {0, 0, 0, 0};
        int inside = 1;
        for (i = 0; i < count; i++) {
            inside = 1;
            src = 0;
            for (d = 0; d < ndim; d++) {
                int64_t in_idx = idx[d] - widths[2 * d];
                if (in_idx < 0 || in_idx >= a->shape[d]) {
                    inside = 0;
                    break;
                }
                spos[d] = in_idx;
                src += in_idx * in_strides[d];
            }
            if (inside) {
                memcpy((char *)out->data + i * width, (const char *)a->data + src * width, (size_t)width);
            }
            for (d = ndim - 1; d >= 0; d--) {
                idx[d]++;
                if (idx[d] < out_shape[d]) {
                    break;
                }
                idx[d] = 0;
            }
        }
    }
    return out;
}

/* ldexp - the exact exponent scale x * 2**y, the float family reading:
   an integer x promotes to float64, float32 stays float32 when both
   sides spell it. y is the integer exponent array. ldexp is bit
   manipulation, no rounding water. */
PsNd *ps_nd_ldexp(PsNd *left_in, PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    is32 = left->dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, is32 ? 4 : 8, is32 ? PS_ND_FLOAT32 : PS_ND_FLOAT64, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    if (is32) {
        for (i = 0; i < count; i++) {
            ps_nd_set(out, i, (double)ldexpf((float)ps_nd_get(left, i), (int)ps_nd_get_i64(right, i)));
        }
    } else {
        for (i = 0; i < count; i++) {
            ps_nd_set(out, i, ldexp(ps_nd_get(left, i), (int)ps_nd_get_i64(right, i)));
        }
    }
    return out;
}

/* nextafter - the next representable toward the second operand. Bit
   manipulation again: byte-exact in any libm. */
PsNd *ps_nd_nextafter(PsNd *left_in, PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        out_dtype = PS_ND_FLOAT64;
    }
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    if (is32) {
        for (i = 0; i < count; i++) {
            ps_nd_set(out, i, (double)nextafterf((float)ps_nd_get(left, i), (float)ps_nd_get(right, i)));
        }
    } else {
        for (i = 0; i < count; i++) {
            ps_nd_set(out, i, nextafter(ps_nd_get(left, i), ps_nd_get(right, i)));
        }
    }
    return out;
}

/* fmod - the truncated remainder, C semantics where % is floor-mod:
   exact arithmetic in both widths, integers ride the width-wrapping
   truncated division remainder, zero divisor answers nan for the float
   family (numpy's invalid-value warning path) and zero for integers -
   the hardware remainder of the wrapped division, the same reading the
   mod operator already gives. */
static PsNd *ps_nd_fmod_pair(PsNd *left_in, PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    if (out_dtype == PS_ND_FLOAT32 || out_dtype == PS_ND_FLOAT64) {
        for (i = 0; i < count; i++) {
            double a = ps_nd_get(left, i);
            double b = ps_nd_get(right, i);
            double v = is32 ? (double)fmodf((float)a, (float)b) : fmod(a, b);
            ps_nd_set(out, i, v);
        }
    } else {
        int64_t width32 = out_dtype == PS_ND_INT32;
        for (i = 0; i < count; i++) {
            int64_t a = ps_nd_get_i64(left, i);
            int64_t b = ps_nd_get_i64(right, i);
            int64_t v;
            if (b == 0) {
                v = 0;
            } else if (width32) {
                v = (int32_t)a % (int32_t)b;
            } else {
                v = a % b;
            }
            ps_nd_set_i64(out, i, v);
        }
    }
    return out;
}

PsNd *ps_nd_fmod(PsNd *left, PsNd *right) { return ps_nd_fmod_pair(left, right); }

/* fmax/fmin - the nan-ignoring maximum and minimum: where maximum
   propagates the nan, fmax answers the other side; both nan stays nan. */
static PsNd *ps_nd_fminmax(PsNd *left_in, PsNd *right_in, int64_t which) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    if (out_dtype == PS_ND_FLOAT32 || out_dtype == PS_ND_FLOAT64) {
        for (i = 0; i < count; i++) {
            double a = ps_nd_get(left, i);
            double b = ps_nd_get(right, i);
            int an = a != a;
            int bn = b != b;
            double v;
            if (an && bn) {
                v = a;
            } else if (an) {
                v = b;
            } else if (bn) {
                v = a;
            } else {
                v = which == 0 ? (a > b ? a : b) : (a < b ? a : b);
            }
            ps_nd_set(out, i, v);
        }
    } else {
        for (i = 0; i < count; i++) {
            int64_t a = ps_nd_get_i64(left, i);
            int64_t b = ps_nd_get_i64(right, i);
            ps_nd_set_i64(out, i, which == 0 ? (a > b ? a : b) : (a < b ? a : b));
        }
    }
    return out;
}

PsNd *ps_nd_fmax(PsNd *left, PsNd *right) { return ps_nd_fminmax(left, right, 0); }
PsNd *ps_nd_fmin(PsNd *left, PsNd *right) { return ps_nd_fminmax(left, right, 1); }

/* heaviside - the step: negative answers zero, positive answers one,
   exact zero answers the second operand, nan answers nan. The answer is
   always float64, numpy's reading. */
PsNd *ps_nd_heaviside(PsNd *left_in, PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out = ps_nd_alloc(count, 8, PS_ND_FLOAT64, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        double a = ps_nd_get(left, i);
        double v;
        if (a != a) {
            v = a;
        } else if (a < 0.0) {
            v = 0.0;
        } else if (a > 0.0) {
            v = 1.0;
        } else {
            v = ps_nd_get(right, i);
        }
        ps_nd_set(out, i, v);
    }
    return out;
}

/* gcd/lcm over integer arrays, the width-wrapping reading numpy gives:
   the arithmetic rides the width's two's-complement wrap, the gcd answer
   is sign-normalized positive - bar the INT_MIN edge whose negation
   wraps back, numpy's answer too. */
static int64_t ps_nd_gcd_cell(int64_t a, int64_t b) {
    uint64_t ua = a < 0 ? (uint64_t)(-(a + 1)) + 1 : (uint64_t)a;
    uint64_t ub = b < 0 ? (uint64_t)(-(b + 1)) + 1 : (uint64_t)b;
    while (ub != 0) {
        uint64_t t = ub;
        ub = ua % ub;
        ua = t;
    }
    return (int64_t)ua;
}

static PsNd *ps_nd_gcd_lcm(PsNd *left_in, PsNd *right_in, int64_t which) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    is32 = out_dtype == PS_ND_INT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        int64_t a = ps_nd_get_i64(left, i);
        int64_t b = ps_nd_get_i64(right, i);
        int64_t g = ps_nd_gcd_cell(a, b);
        int64_t v;
        if (which == 0) {
            v = g;
        } else {
            /* lcm: zero either side answers zero; otherwise the
               width-wrapping a/g*b magnitude. */
            if (a == 0 || b == 0) {
                v = 0;
            } else {
                uint64_t ua = a < 0 ? (uint64_t)(-(a + 1)) + 1 : (uint64_t)a;
                uint64_t ub = b < 0 ? (uint64_t)(-(b + 1)) + 1 : (uint64_t)b;
                uint64_t ug = (uint64_t)g;
                v = (int64_t)((ua / ug) * ub);
            }
        }
        if (is32) {
            ps_nd_set_i64(out, i, (int32_t)v);
        } else {
            ps_nd_set_i64(out, i, v);
        }
    }
    return out;
}

PsNd *ps_nd_gcd(PsNd *left, PsNd *right) { return ps_nd_gcd_lcm(left, right, 0); }
PsNd *ps_nd_lcm(PsNd *left, PsNd *right) { return ps_nd_gcd_lcm(left, right, 1); }

PsNd *ps_nd_pow(PsNd *left_in, PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        int64_t width = out_dtype == PS_ND_INT32 ? 4 : 8;
        for (i = 0; i < count; i++) {
            int64_t b = ps_nd_get_i64(left, i);
            int64_t e = ps_nd_get_i64(right, i);
            uint64_t r;
            if (e < 0) {
                ps_raise_cstr(PS_VALUE, "Integers to negative integer powers are not allowed.");
            }
            r = ps_nd_pow_uint((uint64_t)b, (uint64_t)e);
            if (width == 4) {
                r = (uint64_t)(uint32_t)r;
            }
            ps_nd_set_i64(out, i, (int64_t)r);
        }
    } else {
        for (i = 0; i < count; i++) {
            double x = ps_nd_get(left, i);
            double y = ps_nd_get(right, i);
            double r = pow(x, y);
            if (is32) {
                r = (double)(float)powf((float)x, (float)y);
            }
            ps_nd_set(out, i, r);
        }
    }
    return out;
}

/* `atan2` / `hypot`: the float-family binaries - integer inputs promote
   to float64, the way numpy's family reads them. */
static PsNd *ps_nd_float_binary(PsNd *left_in, PsNd *right_in, int64_t which) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        out_dtype = PS_ND_FLOAT64;
    }
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        double a = ps_nd_get(left, i);
        double b = ps_nd_get(right, i);
        double r;
        if (which == 0) {
            r = is32 ? (double)atan2f((float)a, (float)b) : atan2(a, b);
        } else {
            r = is32 ? (double)hypotf((float)a, (float)b) : hypot(a, b);
        }
        ps_nd_set(out, i, r);
    }
    return out;
}

PsNd *ps_nd_atan2(PsNd *left, PsNd *right) { return ps_nd_float_binary(left, right, 0); }
PsNd *ps_nd_hypot(PsNd *left, PsNd *right) { return ps_nd_float_binary(left, right, 1); }

/* `all` / `any`: the truth reduction over the whole array. numpy reads
   nonzero as true - nan counts, being nonzero - and the empty array
   answers the identity: true for all, false for any. The result rides
   as an int64 zero or one; the emitter narrows it to the bool. */
int64_t ps_nd_all(PsNd *a) {
    int64_t i;
    for (i = 0; i < a->count; i++) {
        if (ps_nd_get(a, i) == 0.0) {
            return 0;
        }
    }
    return 1;
}

int64_t ps_nd_any(PsNd *a) {
    int64_t i;
    for (i = 0; i < a->count; i++) {
        if (ps_nd_get(a, i) != 0.0) {
            return 1;
        }
    }
    return 0;
}

/* `clip(a, min, max)`: clamping to scalar bounds. The bound scalars ride
   as doubles with the result dtype decided at lowering time - numpy's
   weak-scalar rule: python ints never upcast the array, python floats
   upcast an integer array to float64 but not a float32 one. nan passes
   through: both comparisons are false, so the value survives. */
PsNd *ps_nd_clip(PsNd *a, int64_t out_dtype, double lo, double hi) {
    int64_t count = a->count;
    int64_t i;
    PsNd *out = ps_nd_new_like(a, out_dtype);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        int64_t ilo = (int64_t)lo;
        int64_t ihi = (int64_t)hi;
        for (i = 0; i < count; i++) {
            int64_t v = ps_nd_get_i64(a, i);
            int64_t r = v < ilo ? ilo : (v > ihi ? ihi : v);
            ps_nd_set_i64(out, i, r);
        }
    } else {
        int64_t is32 = out_dtype == PS_ND_FLOAT32;
        for (i = 0; i < count; i++) {
            double v = ps_nd_get(a, i);
            double r = v < lo ? lo : (v > hi ? hi : v);
            if (is32) {
                r = (double)(float)r;
            }
            ps_nd_set(out, i, r);
        }
    }
    return out;
}

/* `copysign`: the magnitude of the left with the sign of the right, a
   bit operation exact in every case. numpy's dtype family is the float
   one - integer inputs promote to float64 - and the promotion of a
   mixed pair rides the multiplication table. */
PsNd *ps_nd_copysign(PsNd *left_in, PsNd *right_in) {
    const PsNd *left;
    const PsNd *right;
    int64_t out_ndim;
    int64_t count;
    int64_t i;
    int64_t out_dtype;
    int64_t is32;
    PsNd *out;
    ps_nd_broadcast_pair(left_in, right_in, &left, &right, &out_ndim);
    count = left->count;
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, left->dtype, right->dtype);
    if (out_dtype == PS_ND_INT32 || out_dtype == PS_ND_INT64) {
        out_dtype = PS_ND_FLOAT64;
    }
    is32 = out_dtype == PS_ND_FLOAT32;
    out = ps_nd_alloc(count, ps_nd_width(out_dtype), out_dtype, out_ndim);
    memcpy(out->shape, left->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        double mag = ps_nd_get(left, i);
        double sign = ps_nd_get(right, i);
        double r = copysign(mag, sign);
        if (is32) {
            r = (double)(float)r;
        }
        ps_nd_set(out, i, r);
    }
    return out;
}

/* `signbit`: the sign bit as a bool array - negative zero counts, the
   way numpy reads it. Integers answer from their sign. */
PsNd *ps_nd_signbit(PsNd *a) {
    int64_t count = a->count;
    int64_t i;
    PsNd *out = ps_nd_alloc(count, 1, PS_ND_BOOL, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        uint8_t bit;
        if (a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64) {
            bit = ps_nd_get_i64(a, i) < 0 ? 1 : 0;
        } else {
            bit = signbit(ps_nd_get(a, i)) ? 1 : 0;
        }
        ((uint8_t *)out->data)[i] = bit;
    }
    return out;
}

/* `reciprocal`: 1/x. The float form is a single rounding, exact by
   IEEE; the integer form is numpy's integer division of 1 by x, zero
   for every magnitude past 1 and a divide-by-zero at 0 - except numpy
   does not raise, it answers 0. */
PsNd *ps_nd_reciprocal(PsNd *a) {
    int64_t count = a->count;
    int64_t i;
    int64_t is32 = a->dtype == PS_ND_FLOAT32;
    PsNd *out = ps_nd_new_like(a, a->dtype);
    if (a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64) {
        for (i = 0; i < count; i++) {
            int64_t x = ps_nd_get_i64(a, i);
            int64_t r;
            if (x == 0) {
                /* numpy's integer division by zero does not raise: the
                   hardware quotient of the wrapped division is the width's
                   minimum. */
                r = a->dtype == PS_ND_INT32 ? -2147483648LL : (-9223372036854775807LL - 1);
            } else {
                r = x == 1 ? 1 : (x == -1 ? -1 : 0);
            }
            ps_nd_set_i64(out, i, r);
        }
    } else {
        for (i = 0; i < count; i++) {
            double r = 1.0 / ps_nd_get(a, i);
            if (is32) {
                r = (double)(float)r;
            }
            ps_nd_set(out, i, r);
        }
    }
    return out;
}

/* `isnan` / `isinf` / `isfinite`: the bit-test predicates, a bool array
   out. Integers are never nan or infinite, so their answer is the
   constant array - exact against numpy in every case, no floating point
   water at all. */
static PsNd *ps_nd_predicate(PsNd *a, int64_t which) {
    int64_t count = a->count;
    int64_t i;
    PsNd *out = ps_nd_alloc(count, 1, PS_ND_BOOL, a->ndim);
    memcpy(out->shape, a->shape, sizeof out->shape);
    for (i = 0; i < count; i++) {
        double v = ps_nd_get(a, i);
        uint8_t bit;
        if (a->dtype == PS_ND_INT32 || a->dtype == PS_ND_INT64) {
            bit = which == 2 ? 1 : 0;
        } else if (which == 0) {
            bit = isnan(v) ? 1 : 0;
        } else if (which == 1) {
            bit = isinf(v) ? 1 : 0;
        } else {
            bit = isfinite(v) ? 1 : 0;
        }
        ((uint8_t *)out->data)[i] = bit;
    }
    return out;
}

PsNd *ps_nd_isnan(PsNd *a) { return ps_nd_predicate(a, 0); }
PsNd *ps_nd_isinf(PsNd *a) { return ps_nd_predicate(a, 1); }
PsNd *ps_nd_isfinite(PsNd *a) { return ps_nd_predicate(a, 2); }

/* ------------------------------------------------------------------ */
/* matmul                                                              */
/* ------------------------------------------------------------------ */

/* `matmul` / `@` over two 2-D arrays: the (m, k) by (k, n) product, in
   the promoted dtype of the multiplication table. The integer loops
   accumulate in the result width, so the overflow wraps exactly like
   numpy's (modular arithmetic is a ring: every accumulation order
   agrees, so the integer product is bit-exact against any BLAS). The
   float loops accumulate in the naive order, one product-rounded step
   at a time; numpy's BLAS reorders and fuses, so a float product can
   differ from numpy's in the last ulp — the same platform-library
   water the transcendental unary family already swims in, documented
   in the lowering. */
PsNd *ps_nd_matmul(PsNd *a, PsNd *b) {
    int64_t m;
    int64_t k;
    int64_t n;
    int64_t i;
    int64_t j;
    int64_t kk;
    int64_t out_dtype;
    PsNd *out;
    /* The vector cases ride the same flat indexing: a 1-D operand IS the
       row-major layout of the promoted matrix - the vector on the left
       reads as the (1, k) row, the vector on the right as the (k, 1)
       column, and numpy drops the promoted dim of the answer. The
       lowering answers the output rank statically; the vector-vector
       case answers a scalar the ndarray type does not spell and is
       fenced at compile time. */
    if (a->ndim == 2) {
        m = a->shape[0];
        k = a->shape[1];
    } else {
        m = 1;
        k = a->shape[0];
    }
    if (b->ndim == 2) {
        if (b->shape[1] != 0) {
            n = b->shape[1];
        } else {
            n = 1;
        }
        if (k != b->shape[0]) {
            ps_raise_cstr(PS_VALUE, "matmul: core dimension mismatch");
        }
    } else {
        n = 1;
        if (k != b->shape[0]) {
            ps_raise_cstr(PS_VALUE, "matmul: core dimension mismatch");
        }
    }
    out_dtype = ps_nd_result_dtype(PS_ND_MUL, a->dtype, b->dtype);
    if (a->ndim == 2 && b->ndim == 2) {
        out = ps_nd_alloc(m * n, ps_nd_width(out_dtype), out_dtype, 2);
        out->shape[0] = m;
        out->shape[1] = n;
    } else {
        out = ps_nd_alloc(m * n, ps_nd_width(out_dtype), out_dtype, 1);
        out->shape[0] = m * n;
    }
    if (out_dtype == PS_ND_INT32) {
        for (i = 0; i < m; i++) {
            for (j = 0; j < n; j++) {
                int32_t acc = 0;
                for (kk = 0; kk < k; kk++) {
                    int32_t x = (int32_t)ps_nd_get_i64(a, i * k + kk);
                    int32_t y = (int32_t)ps_nd_get_i64(b, kk * n + j);
                    acc = (int32_t)(acc + (int32_t)(x * y));
                }
                ((int32_t *)out->data)[i * n + j] = acc;
            }
        }
    } else if (out_dtype == PS_ND_INT64) {
        for (i = 0; i < m; i++) {
            for (j = 0; j < n; j++) {
                int64_t acc = 0;
                for (kk = 0; kk < k; kk++) {
                    int64_t x = ps_nd_get_i64(a, i * k + kk);
                    int64_t y = ps_nd_get_i64(b, kk * n + j);
                    acc = (int64_t)((uint64_t)acc + (uint64_t)x * (uint64_t)y);
                }
                ((int64_t *)out->data)[i * n + j] = acc;
            }
        }
    } else if (out_dtype == PS_ND_FLOAT32) {
        for (i = 0; i < m; i++) {
            for (j = 0; j < n; j++) {
                float acc = 0.0f;
                for (kk = 0; kk < k; kk++) {
                    float x = (float)ps_nd_get(a, i * k + kk);
                    float y = (float)ps_nd_get(b, kk * n + j);
                    acc = acc + x * y;
                }
                ((float *)out->data)[i * n + j] = acc;
            }
        }
    } else {
        for (i = 0; i < m; i++) {
            for (j = 0; j < n; j++) {
                double acc = 0.0;
                for (kk = 0; kk < k; kk++) {
                    acc = acc + ps_nd_get(a, i * k + kk) * ps_nd_get(b, kk * n + j);
                }
                ((double *)out->data)[i * n + j] = acc;
            }
        }
    }
    return out;
}

/* ------------------------------------------------------------------ */
/* the reductions                                                      */
/* ------------------------------------------------------------------ */

/* The normalized axis: numpy counts a negative axis from the end, so
   `axis=-1` is the last dimension. An axis outside the array raises the
   runtime error numpy raises (an AxisError, which CPython spells
   ValueError). */
int64_t ps_nd_axis(const PsNd *a, int64_t axis) {
    if (axis < 0) {
        axis += a->ndim;
    }
    if (axis < 0 || axis >= a->ndim) {
        ps_raise_cstr(PS_VALUE, "axis out of bounds");
    }
    return axis;
}

/* The reduction dtype: numpy's sum keeps the array's integer dtype
   widened to int64 for the integer dtypes, and keeps float32 for float32. */
int64_t ps_nd_reduce_dtype(int64_t dtype) {
    if (dtype == PS_ND_INT32 || dtype == PS_ND_INT64) {
        return PS_ND_INT64;
    }
    return dtype;
}

/* `sum`: the total over the whole array, or over one axis. The axis path
   accumulates into a fresh array of the reduced shape. */
PsNd *ps_nd_sum(PsNd *a, int64_t axis, int64_t has_axis) {
    int64_t out_dtype = ps_nd_reduce_dtype(a->dtype);
    int64_t is32 = out_dtype == PS_ND_FLOAT32;
    if (!has_axis) {
        int64_t i;
        PsNd *out = ps_nd_alloc(1, ps_nd_width(out_dtype), out_dtype, 0);
        if (out_dtype == PS_ND_INT64) {
            int64_t total = 0;
            for (i = 0; i < a->count; i++) {
                total = (int64_t)((uint64_t)total + (uint64_t)ps_nd_get_i64(a, i));
            }
            ((int64_t *)out->data)[0] = total;
        } else {
            double total = 0.0;
            for (i = 0; i < a->count; i++) {
                total += ps_nd_get(a, i);
            }
            if (is32) {
                total = (double)(float)total;
            }
            if (out_dtype == PS_ND_FLOAT32) {
                ((float *)out->data)[0] = (float)total;
            } else {
                ((double *)out->data)[0] = total;
            }
        }
        return out;
    }
    axis = ps_nd_axis(a, axis);
    {
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t i;
        int64_t j;
        int64_t k;
        int64_t dim = a->shape[axis];
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis + 1; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * inner, ps_nd_width(out_dtype), out_dtype, a->ndim - 1);
        for (i = 0; i < a->ndim; i++) {
            if (i < axis) {
                out->shape[i] = a->shape[i];
            } else if (i > axis) {
                out->shape[i - 1] = a->shape[i];
            }
        }
        for (i = 0; i < outer; i++) {
            for (j = 0; j < inner; j++) {
                if (out_dtype == PS_ND_INT64) {
                    int64_t total = 0;
                    for (k = 0; k < dim; k++) {
                        total = (int64_t)((uint64_t)total + (uint64_t)ps_nd_get_i64(a, (i * dim + k) * inner + j));
                    }
                    ((int64_t *)out->data)[i * inner + j] = total;
                } else {
                    double total = 0.0;
                    for (k = 0; k < dim; k++) {
                        total += ps_nd_get(a, (i * dim + k) * inner + j);
                    }
                    if (is32) {
                        total = (double)(float)total;
                    }
                    if (out_dtype == PS_ND_FLOAT32) {
                        ((float *)out->data)[i * inner + j] = (float)total;
                    } else {
                        ((double *)out->data)[i * inner + j] = total;
                    }
                }
            }
        }
        return out;
    }
}

/* `min` / `max`: the extreme over the whole array, or over one axis. The
   dtype is the array's own. */
PsNd *ps_nd_extreme(PsNd *a, int64_t axis, int64_t has_axis, int want_max) {
    if (!has_axis) {
        double best;
        int64_t i;
        PsNd *out = ps_nd_alloc(1, ps_nd_width(a->dtype), a->dtype, 0);
        if (a->count == 0) {
            ps_raise_cstr(PS_VALUE, "zero-size array reduction");
        }
        best = ps_nd_get(a, 0);
        for (i = 1; i < a->count; i++) {
            double v = ps_nd_get(a, i);
            if (want_max ? (v > best) : (v < best)) {
                best = v;
            }
        }
        ps_nd_set(out, 0, best);
        return out;
    }
    axis = ps_nd_axis(a, axis);
    {
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t i;
        int64_t j;
        int64_t k;
        int64_t dim = a->shape[axis];
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis + 1; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * inner, ps_nd_width(a->dtype), a->dtype, a->ndim - 1);
        for (i = 0; i < a->ndim; i++) {
            if (i < axis) {
                out->shape[i] = a->shape[i];
            } else if (i > axis) {
                out->shape[i - 1] = a->shape[i];
            }
        }
        for (i = 0; i < outer; i++) {
            for (j = 0; j < inner; j++) {
                double best = ps_nd_get(a, (i * dim) * inner + j);
                for (k = 1; k < dim; k++) {
                    double v = ps_nd_get(a, (i * dim + k) * inner + j);
                    if (want_max ? (v > best) : (v < best)) {
                        best = v;
                    }
                }
                ps_nd_set(out, i * inner + j, best);
            }
        }
        return out;
    }
}

PsNd *ps_nd_min(PsNd *a, int64_t axis, int64_t has_axis) { return ps_nd_extreme(a, axis, has_axis, 0); }
PsNd *ps_nd_max(PsNd *a, int64_t axis, int64_t has_axis) { return ps_nd_extreme(a, axis, has_axis, 1); }

/* `mean`: the arithmetic mean over the whole array, or over one axis. The
   dtype is float64 for the integer dtypes and the array's own for the
   float dtypes. */
PsNd *ps_nd_mean(PsNd *a, int64_t axis, int64_t has_axis) {
    int64_t out_dtype = (a->dtype == PS_ND_FLOAT32 || a->dtype == PS_ND_FLOAT64) ? a->dtype : PS_ND_FLOAT64;
    if (!has_axis) {
        double total = 0.0;
        int64_t i;
        PsNd *out;
        if (a->count == 0) {
            ps_raise_cstr(PS_VALUE, "zero-size array reduction");
        }
        for (i = 0; i < a->count; i++) {
            total += ps_nd_get(a, i);
        }
        out = ps_nd_alloc(1, ps_nd_width(out_dtype), out_dtype, 0);
        if (out_dtype == PS_ND_FLOAT32) {
            ((float *)out->data)[0] = (float)(total / (double)a->count);
        } else {
            ((double *)out->data)[0] = total / (double)a->count;
        }
        return out;
    }
    axis = ps_nd_axis(a, axis);
    axis = ps_nd_axis(a, axis);
    {
        /* The per-axis mean: the sum over that axis, divided by its
           extent. The sum keeps the reduction dtype, so the division
           happens in the output dtype. */
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t i;
        int64_t j;
        int64_t k;
        int64_t dim = a->shape[axis];
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis + 1; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * inner, ps_nd_width(out_dtype), out_dtype, a->ndim - 1);
        for (i = 0; i < a->ndim; i++) {
            if (i < axis) {
                out->shape[i] = a->shape[i];
            } else if (i > axis) {
                out->shape[i - 1] = a->shape[i];
            }
        }
        for (i = 0; i < outer; i++) {
            for (j = 0; j < inner; j++) {
                double total = 0.0;
                for (k = 0; k < dim; k++) {
                    total += ps_nd_get(a, (i * dim + k) * inner + j);
                }
                if (out_dtype == PS_ND_FLOAT32) {
                    ((float *)out->data)[i * inner + j] = (float)(total / (double)dim);
                } else {
                    ((double *)out->data)[i * inner + j] = total / (double)dim;
                }
            }
        }
        return out;
    }
}

/* `var` and `std`: the population variance (numpy defaults to ddof=0).
   The dtype follows `mean`: float64 for the integer dtypes, the array's
   own for the float dtypes. */
PsNd *ps_nd_var(PsNd *a, int64_t axis, int64_t has_axis) {
    int64_t out_dtype = (a->dtype == PS_ND_FLOAT32 || a->dtype == PS_ND_FLOAT64) ? a->dtype : PS_ND_FLOAT64;
    if (!has_axis) {
        double mean;
        double total = 0.0;
        int64_t i;
        PsNd *out;
        if (a->count == 0) {
            ps_raise_cstr(PS_VALUE, "zero-size array reduction");
        }
        {
            double sum = 0.0;
            for (i = 0; i < a->count; i++) {
                sum += ps_nd_get(a, i);
            }
            mean = sum / (double)a->count;
        }
        for (i = 0; i < a->count; i++) {
            double d = ps_nd_get(a, i) - mean;
            total += d * d;
        }
        out = ps_nd_alloc(1, ps_nd_width(out_dtype), out_dtype, 0);
        if (out_dtype == PS_ND_FLOAT32) {
            ((float *)out->data)[0] = (float)(total / (double)a->count);
        } else {
            ((double *)out->data)[0] = total / (double)a->count;
        }
        return out;
    }
    axis = ps_nd_axis(a, axis);
    {
        /* The per-axis variance: the mean per column, then the squared
           deviations of that column. */
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t i;
        int64_t j;
        int64_t k;
        int64_t dim = a->shape[axis];
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis + 1; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * inner, ps_nd_width(out_dtype), out_dtype, a->ndim - 1);
        for (i = 0; i < a->ndim; i++) {
            if (i < axis) {
                out->shape[i] = a->shape[i];
            } else if (i > axis) {
                out->shape[i - 1] = a->shape[i];
            }
        }
        for (i = 0; i < outer; i++) {
            for (j = 0; j < inner; j++) {
                double sum = 0.0;
                double total = 0.0;
                for (k = 0; k < dim; k++) {
                    sum += ps_nd_get(a, (i * dim + k) * inner + j);
                }
                sum /= (double)dim;
                for (k = 0; k < dim; k++) {
                    double d = ps_nd_get(a, (i * dim + k) * inner + j) - sum;
                    total += d * d;
                }
                if (out_dtype == PS_ND_FLOAT32) {
                    ((float *)out->data)[i * inner + j] = (float)(total / (double)dim);
                } else {
                    ((double *)out->data)[i * inner + j] = total / (double)dim;
                }
            }
        }
        return out;
    }
}

/* `std`: the square root of the variance. */
PsNd *ps_nd_std(PsNd *a, int64_t axis, int64_t has_axis) {
    PsNd *v = ps_nd_var(a, axis, has_axis);
    int64_t i;
    for (i = 0; i < v->count; i++) {
        double d = ps_nd_get(v, i);
        ps_nd_set(v, i, sqrt(d < 0.0 ? 0.0 : d));
    }
    return v;
}

/* `argmin` / `argmax`: the index of the extreme, as a flat index over the
   whole array. The axis form is `ps_nd_argmin_axis` / `ps_nd_argmax_axis`
   below. */
PsNd *ps_nd_argmin(PsNd *a) {
    int64_t best = 0;
    int64_t i;
    PsNd *out;
    if (a->count == 0) {
        ps_raise_cstr(PS_VALUE, "attempt to get argmin of an empty sequence");
    }
    for (i = 1; i < a->count; i++) {
        if (ps_nd_get(a, i) < ps_nd_get(a, best)) {
            best = i;
        }
    }
    out = ps_nd_alloc(1, 8, PS_ND_INT64, 0);
    ((int64_t *)out->data)[0] = best;
    return out;
}

PsNd *ps_nd_argmax(PsNd *a) {
    int64_t best = 0;
    int64_t i;
    PsNd *out;
    if (a->count == 0) {
        ps_raise_cstr(PS_VALUE, "attempt to get argmax of an empty sequence");
    }
    for (i = 1; i < a->count; i++) {
        if (ps_nd_get(a, i) > ps_nd_get(a, best)) {
            best = i;
        }
    }
    out = ps_nd_alloc(1, 8, PS_ND_INT64, 0);
    ((int64_t *)out->data)[0] = best;
    return out;
}

/* `argmin` / `argmax` over one axis: the index of the extreme along that
   axis, the way numpy reads it (the index into the axis, not the flat
   index; the first of the equal extremes wins). The result is an int64
   array whose shape is the receiver's shape without the reduced axis. */
PsNd *ps_nd_arg_axis(PsNd *a, int64_t axis, int want_max) {
    int64_t outer = 1;
    int64_t inner = 1;
    int64_t i;
    int64_t j;
    int64_t k;
    int64_t dim;
    PsNd *out;
    axis = ps_nd_axis(a, axis);
    dim = a->shape[axis];
    for (i = 0; i < axis; i++) {
        outer *= a->shape[i];
    }
    for (i = axis + 1; i < a->ndim; i++) {
        inner *= a->shape[i];
    }
    out = ps_nd_alloc(outer * inner, 8, PS_ND_INT64, a->ndim - 1);
    for (i = 0; i < a->ndim; i++) {
        if (i < axis) {
            out->shape[i] = a->shape[i];
        } else if (i > axis) {
            out->shape[i - 1] = a->shape[i];
        }
    }
    for (i = 0; i < outer; i++) {
        for (j = 0; j < inner; j++) {
            double best = ps_nd_get(a, (i * dim) * inner + j);
            int64_t best_k = 0;
            for (k = 1; k < dim; k++) {
                double v = ps_nd_get(a, (i * dim + k) * inner + j);
                if (want_max ? (v > best) : (v < best)) {
                    best = v;
                    best_k = k;
                }
            }
            ((int64_t *)out->data)[i * inner + j] = best_k;
        }
    }
    return out;
}

PsNd *ps_nd_argmin_axis(PsNd *a, int64_t axis) { return ps_nd_arg_axis(a, axis, 0); }

PsNd *ps_nd_argmax_axis(PsNd *a, int64_t axis) { return ps_nd_arg_axis(a, axis, 1); }

/* concatenate - the joining of two same-rank arrays along one axis. The
   result dtype is the pairwise promotion, the copy exact memory layout:
   the row-major blocks decompose into outer/axisdim/inner, each outer
   block copying the left segment then the right. */
PsNd *ps_nd_concat2(PsNd *a, PsNd *b, int64_t axis) {
    int64_t out_dtype = ps_nd_result_dtype(PS_ND_MUL, a->dtype, b->dtype);
    int64_t i;
    axis = ps_nd_axis(a, axis);
    {
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t adim = a->shape[axis];
        int64_t bdim = b->shape[axis];
        int64_t odim = adim + bdim;
        int64_t o;
        int64_t j;
        int64_t k;
        PsNd *out;
        for (i = 0; i < a->ndim; i++) {
            if (i != axis && a->shape[i] != b->shape[i]) {
                ps_raise_cstr(PS_VALUE, "concatenate dimension mismatch");
            }
        }
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis + 1; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * odim * inner, ps_nd_width(out_dtype), out_dtype, a->ndim);
        for (i = 0; i < a->ndim; i++) {
            out->shape[i] = i == axis ? odim : a->shape[i];
        }
        for (o = 0; o < outer; o++) {
            for (j = 0; j < adim; j++) {
                for (k = 0; k < inner; k++) {
                    ps_nd_set(out, (o * odim + j) * inner + k, ps_nd_get(a, (o * adim + j) * inner + k));
                }
            }
            for (j = 0; j < bdim; j++) {
                for (k = 0; k < inner; k++) {
                    ps_nd_set(out, (o * odim + adim + j) * inner + k, ps_nd_get(b, (o * bdim + j) * inner + k));
                }
            }
        }
        return out;
    }
}

/* vstack - the row stacking. 1-D inputs promote to single rows, so the
   answer is always one rank above the flat input; 2-D inputs join along
   axis zero. */
PsNd *ps_nd_vstack(PsNd *a, PsNd *b) {
    if (a->ndim == 1) {
        int64_t out_dtype = ps_nd_result_dtype(PS_ND_MUL, a->dtype, b->dtype);
        int64_t an = a->shape[0];
        int64_t bn = b->shape[0];
        int64_t i;
        PsNd *out;
        if (an != bn) {
            ps_raise_cstr(PS_VALUE, "vstack dimension mismatch");
        }
        out = ps_nd_alloc(2 * an, ps_nd_width(out_dtype), out_dtype, 2);
        out->shape[0] = 2;
        out->shape[1] = an;
        for (i = 0; i < an; i++) {
            ps_nd_set(out, i, ps_nd_get(a, i));
            ps_nd_set(out, an + i, ps_nd_get(b, i));
        }
        return out;
    }
    return ps_nd_concat2(a, b, 0);
}

/* hstack - the column stacking: the flat concatenation for 1-D inputs,
   the axis-one join for 2-D. */
PsNd *ps_nd_hstack(PsNd *a, PsNd *b) {
    if (a->ndim == 1) {
        return ps_nd_concat2(a, b, 0);
    }
    return ps_nd_concat2(a, b, 1);
}

/* stack - the joining along a new axis. The inputs share the shape; the
   answer inserts the axis dimension of size two for the pairwise fold.
   The flat layout interleaves in blocks of the inner extent: each outer
   repetition copies the whole left block then the whole right block. */
PsNd *ps_nd_stack2(PsNd *a, PsNd *b, int64_t axis) {
    int64_t out_dtype = ps_nd_result_dtype(PS_ND_MUL, a->dtype, b->dtype);
    int64_t i;
    if (a->count != b->count) {
        ps_raise_cstr(PS_VALUE, "stack dimension mismatch");
    }
    for (i = 0; i < a->ndim; i++) {
        if (a->shape[i] != b->shape[i]) {
            ps_raise_cstr(PS_VALUE, "stack dimension mismatch");
        }
    }
    if (axis < 0) {
        axis += a->ndim + 1;
    }
    if (axis < 0 || axis > a->ndim) {
        ps_raise_cstr(PS_VALUE, "stack axis out of range");
    }
    {
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t o;
        int64_t k;
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= a->shape[i];
        }
        for (i = axis; i < a->ndim; i++) {
            inner *= a->shape[i];
        }
        out = ps_nd_alloc(outer * 2 * inner, ps_nd_width(out_dtype), out_dtype, a->ndim + 1);
        for (i = 0; i <= a->ndim; i++) {
            if (i < axis) {
                out->shape[i] = a->shape[i];
            } else if (i == axis) {
                out->shape[i] = 2;
            } else {
                out->shape[i] = a->shape[i - 1];
            }
        }
        for (o = 0; o < outer; o++) {
            for (k = 0; k < inner; k++) {
                ps_nd_set(out, (o * 2) * inner + k, ps_nd_get(a, o * inner + k));
                ps_nd_set(out, (o * 2 + 1) * inner + k, ps_nd_get(b, o * inner + k));
            }
        }
        return out;
    }
}

/* stack_flat - the new-axis join of n same-shaped inputs whose data
   arrives as the flat concatenation in input order. The template names
   the shared input shape; the answer inserts the axis dimension of size
   n. The flat layout interleaves in blocks of the inner extent: output
   position (o, k, j) reads input k element (o, j), which the
   concatenation laid at k * icount + o * inner + j. Exact for any n. */
PsNd *ps_nd_stack_flat(PsNd *templ, PsNd *flat, int64_t n, int64_t axis) {
    int64_t i;
    if (axis < 0) {
        axis += templ->ndim + 1;
    }
    if (axis < 0 || axis > templ->ndim) {
        ps_raise_cstr(PS_VALUE, "stack axis out of range");
    }
    if (flat->count != templ->count * n) {
        ps_raise_cstr(PS_VALUE, "stack dimension mismatch");
    }
    {
        int64_t outer = 1;
        int64_t inner = 1;
        int64_t icount = templ->count;
        int64_t o;
        int64_t k;
        int64_t j;
        PsNd *out;
        for (i = 0; i < axis; i++) {
            outer *= templ->shape[i];
        }
        for (i = axis; i < templ->ndim; i++) {
            inner *= templ->shape[i];
        }
        out = ps_nd_alloc(flat->count, ps_nd_width(flat->dtype), flat->dtype, templ->ndim + 1);
        for (i = 0; i <= templ->ndim; i++) {
            if (i < axis) {
                out->shape[i] = templ->shape[i];
            } else if (i == axis) {
                out->shape[i] = n;
            } else {
                out->shape[i] = templ->shape[i - 1];
            }
        }
        for (o = 0; o < outer; o++) {
            for (k = 0; k < n; k++) {
                for (j = 0; j < inner; j++) {
                    ps_nd_set(out, (o * n + k) * inner + j, ps_nd_get(flat, k * icount + o * inner + j));
                }
            }
        }
        return out;
    }
}

/* split_n / split_indices - the dividing of a 1-D array into the pieces,
   answering the list of the subarrays as a sequence of pointers, the
   same layout the emitter's list reads. Each piece is a fresh copy in
   the receiver dtype; the equal-sections form refuses a count that does
   not divide evenly, the indices form cuts at the positions the way
   numpy does, empty pieces included. */
PsNd *ps_nd_slice_copy(PsNd *a, int64_t lo, int64_t hi);

PsSeq *ps_nd_split_n(PsNd *a, int64_t n) {
    int64_t count = a->count;
    int64_t i;
    PsSeq *out;
    if (n <= 0) {
        ps_raise_cstr(PS_VALUE, "split sections must be positive");
    }
    if (count % n != 0) {
        ps_raise_cstr(PS_VALUE, "array split does not result in an equal division");
    }
    out = ps_seq_new((int64_t)sizeof(PsNd *), 0);
    {
        int64_t step = count / n;
        for (i = 0; i < n; i++) {
            PsNd *piece = ps_nd_slice_copy(a, i * step, (i + 1) * step);
            ps_seq_push(out, &piece);
        }
    }
    return out;
}

PsSeq *ps_nd_split_indices(PsNd *a, PsNd *idx) {
    int64_t count = a->count;
    int64_t ncuts = idx->count;
    int64_t i;
    PsSeq *out = ps_seq_new((int64_t)sizeof(PsNd *), 0);
    int64_t prev = 0;
    for (i = 0; i <= ncuts; i++) {
        int64_t cut;
        PsNd *piece;
        if (i == ncuts) {
            cut = count;
        } else {
            cut = ps_nd_get_i64(idx, i);
            if (cut < 0) {
                cut += count;
            }
            if (cut < 0) {
                cut = 0;
            }
            if (cut > count) {
                cut = count;
            }
        }
        piece = ps_nd_slice_copy(a, prev, cut);
        ps_seq_push(out, &piece);
        prev = cut;
    }
    return out;
}

/* The flat copy of the half-open range [lo, hi), clamped to the array. */
PsNd *ps_nd_slice_copy(PsNd *a, int64_t lo, int64_t hi) {
    int64_t i;
    PsNd *out;
    if (lo < 0) {
        lo = 0;
    }
    if (hi > a->count) {
        hi = a->count;
    }
    if (hi < lo) {
        hi = lo;
    }
    out = ps_nd_alloc(hi - lo, ps_nd_width(a->dtype), a->dtype, 1);
    out->shape[0] = hi - lo;
    for (i = lo; i < hi; i++) {
        ps_nd_set(out, i - lo, ps_nd_get(a, i));
    }
    return out;
}

/* flatnonzero - the flat indices of the nonzero elements, in the flat
   order, an int64 array. count_nonzero - their number as a scalar, the
   same scan. Both exact memory-order work over any dtype: zero tests
   read the element the way the dtype spells. */
PsNd *ps_nd_flatnonzero(PsNd *a) {
    int64_t count = 0;
    int64_t i;
    PsNd *out;
    int64_t at = 0;
    for (i = 0; i < a->count; i++) {
        if (ps_nd_get(a, i) != 0.0) {
            count++;
        }
    }
    out = ps_nd_alloc(count, 8, PS_ND_INT64, 1);
    out->shape[0] = count;
    for (i = 0; i < a->count; i++) {
        if (ps_nd_get(a, i) != 0.0) {
            ((int64_t *)out->data)[at] = i;
            at++;
        }
    }
    return out;
}

int64_t ps_nd_count_nonzero(PsNd *a) {
    int64_t count = 0;
    int64_t i;
    for (i = 0; i < a->count; i++) {
        if (ps_nd_get(a, i) != 0.0) {
            count++;
        }
    }
    return count;
}

/* unique - the sorted unique values. The sort rides the same machinery
   as ps_nd_sort, so the nan ordering and the dtype water are the
   sort own; the scan keeps the first of each run. Exact memory work. */
PsNd *ps_nd_unique(PsNd *a) {
    PsNd *sorted = ps_nd_sort(a);
    int64_t count = 0;
    int64_t i;
    PsNd *out;
    int64_t at = 0;
    if (sorted->count == 0) {
        return sorted;
    }
    count = 1;
    for (i = 1; i < sorted->count; i++) {
        double prev = ps_nd_get(sorted, i - 1);
        double cur = ps_nd_get(sorted, i);
        int64_t prev_i = ps_nd_get_i64(sorted, i - 1);
        int64_t cur_i = ps_nd_get_i64(sorted, i);
        int same;
        if (sorted->dtype == PS_ND_INT32 || sorted->dtype == PS_ND_INT64 || sorted->dtype == PS_ND_BOOL) {
            same = prev_i == cur_i;
        } else {
            same = prev == cur || (prev != prev && cur != cur);
        }
        if (!same) {
            count++;
        }
    }
    out = ps_nd_alloc(count, ps_nd_width(sorted->dtype), sorted->dtype, 1);
    out->shape[0] = count;
    ps_nd_set(out, 0, ps_nd_get(sorted, 0));
    if (sorted->dtype == PS_ND_INT32 || sorted->dtype == PS_ND_INT64 || sorted->dtype == PS_ND_BOOL) {
        ps_nd_set_i64(out, 0, ps_nd_get_i64(sorted, 0));
    }
    at = 1;
    for (i = 1; i < sorted->count; i++) {
        double prev = ps_nd_get(sorted, i - 1);
        double cur = ps_nd_get(sorted, i);
        int64_t prev_i = ps_nd_get_i64(sorted, i - 1);
        int64_t cur_i = ps_nd_get_i64(sorted, i);
        int same;
        if (sorted->dtype == PS_ND_INT32 || sorted->dtype == PS_ND_INT64 || sorted->dtype == PS_ND_BOOL) {
            same = prev_i == cur_i;
        } else {
            same = prev == cur || (prev != prev && cur != cur);
        }
        if (!same) {
            if (sorted->dtype == PS_ND_INT32 || sorted->dtype == PS_ND_INT64 || sorted->dtype == PS_ND_BOOL) {
                ps_nd_set_i64(out, at, cur_i);
            } else {
                ps_nd_set(out, at, cur);
            }
            at++;
        }
    }
    return out;
}

/* vdot - the vector dot product of two 1-D arrays of the same length:
   the sum of the elementwise products. The integer widths wrap in the
   width the way numpy own integer loop does, the products and the sums
   both; the float widths accumulate the way the reduction machinery
   reads, the same reordering water as the matrix product. The answer
   is a scalar, so the runtime answers the 0-d array the scalar
   reductions do and the emitter reads the number out of it. */
PsNd *ps_nd_vdot(PsNd *a, PsNd *b) {
    int64_t out_dtype = ps_nd_result_dtype(PS_ND_MUL, a->dtype, b->dtype);
    int64_t is32 = out_dtype == PS_ND_FLOAT32;
    PsNd *out;
    int64_t i;
    if (a->count != b->count) {
        ps_raise_cstr(PS_VALUE, "dot dimension mismatch");
    }
    out = ps_nd_alloc(1, ps_nd_width(out_dtype), out_dtype, 0);
    if (out_dtype == PS_ND_INT32) {
        uint32_t total = 0;
        for (i = 0; i < a->count; i++) {
            uint32_t x = (uint32_t)ps_nd_get_i64(a, i);
            uint32_t y = (uint32_t)ps_nd_get_i64(b, i);
            total = total + x * y;
        }
        ((int32_t *)out->data)[0] = (int32_t)total;
    } else if (out_dtype == PS_ND_INT64) {
        uint64_t total = 0;
        for (i = 0; i < a->count; i++) {
            uint64_t x = (uint64_t)ps_nd_get_i64(a, i);
            uint64_t y = (uint64_t)ps_nd_get_i64(b, i);
            total = total + x * y;
        }
        ((int64_t *)out->data)[0] = (int64_t)total;
    } else {
        double total = 0.0;
        for (i = 0; i < a->count; i++) {
            total = total + ps_nd_get(a, i) * ps_nd_get(b, i);
        }
        if (is32) {
            total = (double)(float)total;
        }
        if (out_dtype == PS_ND_FLOAT32) {
            ((float *)out->data)[0] = (float)total;
        } else {
            ((double *)out->data)[0] = total;
        }
    }
    return out;
}
