/* R1-R5 helpers: list/dict method cores, str tier-2 methods, scalar casts.

All strings and bytes are PsBuf cells ({i64 len, char *data}); comparisons are
bytewise, which pins the whole surface to ASCII/Latin-1 semantics. Every
mutating helper works in place on the caller's PsSeq/PsMap.
*/

#include "ps_rt.h"
#include "ps_rc.h"

#include <math.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char *ps_cell(PsSeq *s, int64_t i) {
    return (char *)s->data + (size_t)i * (size_t)s->elem;
}

static void ps_seq_gap(PsSeq *s) {
    if (s->len == s->cap) {
        int64_t cap = s->cap == 0 ? 4 : s->cap * 2;
        void *data;
        if ((uint64_t)cap > UINT64_MAX / (uint64_t)s->elem) {
            ps_raise_code(PS_OVERFLOW);
        }
        data = realloc(s->data, (size_t)cap * (size_t)s->elem);
        if (data == NULL) {
            abort();
        }
        s->data = data;
        s->cap = cap;
    }
}

static void ps_push_view(PsSeq *seq, const char *p, int64_t n) {
    PsBuf piece;
    ps_buf_copy(&piece, p, n);
    ps_seq_push(seq, &piece);
}

/* list core (R2) */

PsSeq *ps_seq_concat(PsSeq *a, PsSeq *b) {
    PsSeq *out;
    if (a->elem != b->elem) {
        ps_raise_cstr(PS_VALUE, "list concat element size mismatch");
    }
    out = ps_seq_new_k(a->elem, a->len + b->len, a->cell_kind);
    if (a->len > 0) {
        memcpy(out->data, a->data, (size_t)a->len * (size_t)a->elem);
    }
    if (b->len > 0) {
        memcpy(ps_cell(out, a->len), b->data, (size_t)b->len * (size_t)b->elem);
    }
    for (int64_t i = 0; i < out->len; i++) {
        ps_seq_cell_retain(out, ps_cell(out, i));
    }
    return out;
}

PsSeq *ps_seq_repeat(PsSeq *s, int64_t n) {
    int64_t copied;
    int64_t total;
    PsSeq *out;
    if (n <= 0) {
        return ps_seq_new_k(s->elem, 0, s->cell_kind);
    }
    total = s->len * n;
    out = ps_seq_new_k(s->elem, total, s->cell_kind);
    if (s->len == 0) {
        return out;
    }
    memcpy(out->data, s->data, (size_t)s->len * (size_t)s->elem);
    /* Exponential copy: after the first repetition lands, double what is
       already in place - log2(n) memcpy calls of growing size instead of n
       calls at the source width, which for the `[v] * k` idiom (len 1) is
       the difference between 7 copies and 79 for a row-width fill. */
    copied = s->len;
    while (copied < total) {
        int64_t chunk = copied < total - copied ? copied : total - copied;
        memcpy((char *)out->data + (size_t)copied * (size_t)s->elem, out->data, (size_t)chunk * (size_t)s->elem);
        copied += chunk;
    }
    for (int64_t i = 0; i < out->len; i++) {
        ps_seq_cell_retain(out, ps_cell(out, i));
    }
    return out;
}

void ps_seq_extend(PsSeq *dst, PsSeq *src) {
    int64_t i;
    if (dst->elem != src->elem) {
        ps_raise_cstr(PS_VALUE, "list extend element size mismatch");
    }
    for (i = 0; i < src->len; i++) {
        void *cell = ps_cell(src, i);
        ps_seq_cell_retain(dst, cell);
        ps_seq_push(dst, cell);
    }
}

void ps_seq_insert(PsSeq *s, int64_t i, void *src) {
    if (i < 0) {
        i += s->len;
        if (i < 0) {
            i = 0;
        }
    }
    if (i > s->len) {
        i = s->len;
    }
    ps_seq_gap(s);
    memmove(ps_cell(s, i + 1), ps_cell(s, i), (size_t)(s->len - i) * (size_t)s->elem);
    memcpy(ps_cell(s, i), src, (size_t)s->elem);
    s->len += 1;
    ps_seq_index_invalidate(s);
}

void ps_seq_reverse(PsSeq *s) {
    char *tmp = malloc((size_t)s->elem);
    int64_t i;
    if (tmp == NULL) {
        abort();
    }
    for (i = 0; i < s->len / 2; i++) {
        char *a = ps_cell(s, i);
        char *b = ps_cell(s, s->len - 1 - i);
        memcpy(tmp, a, (size_t)s->elem);
        memcpy(a, b, (size_t)s->elem);
        memcpy(b, tmp, (size_t)s->elem);
    }
    free(tmp);
    ps_seq_index_invalidate(s);
}

static int ps_cmp_i64(const void *a, const void *b) {
    int64_t x = *(const int64_t *)a, y = *(const int64_t *)b;
    return x < y ? -1 : x > y ? 1 : 0;
}

static int ps_cmp_f64(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    if (x != x || y != y) {
        return 0;
    }
    return x < y ? -1 : x > y ? 1 : 0;
}

static int ps_cmp_buf(const void *a, const void *b) {
    const PsBuf *x = a, *y = b;
    int64_t n = x->len < y->len ? x->len : y->len;
    int c = n > 0 ? memcmp(x->data, y->data, (size_t)n) : 0;
    if (c != 0) {
        return c;
    }
    return x->len < y->len ? -1 : x->len > y->len ? 1 : 0;
}

void ps_seq_sort_i64(PsSeq *s, int64_t desc) {
    qsort(s->data, (size_t)s->len, (size_t)s->elem, ps_cmp_i64);
    if (desc) {
        ps_seq_reverse(s);
    }
    ps_seq_index_invalidate(s);
}

void ps_seq_sort_f64(PsSeq *s, int64_t desc) {
    qsort(s->data, (size_t)s->len, (size_t)s->elem, ps_cmp_f64);
    if (desc) {
        ps_seq_reverse(s);
    }
    ps_seq_index_invalidate(s);
}

void ps_seq_sort_buf(PsSeq *s, int64_t desc) {
    qsort(s->data, (size_t)s->len, (size_t)s->elem, ps_cmp_buf);
    if (desc) {
        ps_seq_reverse(s);
    }
    ps_seq_index_invalidate(s);
}

/* int.bit_count counts the ones of the absolute value; the unsigned
   negation keeps INT64_MIN correct. */
int64_t ps_int_bit_count(int64_t v) {
    uint64_t x = v < 0 ? 0ULL - (uint64_t)v : (uint64_t)v;
    int64_t count = 0;
    while (x) {
        count += (int64_t)(x & 1);
        x >>= 1;
    }
    return count;
}

/* int.bit_length is the bit length of the absolute value, zero for zero. */
int64_t ps_int_bit_length(int64_t v) {
    uint64_t x = v < 0 ? 0ULL - (uint64_t)v : (uint64_t)v;
    int64_t length = 0;
    while (x) {
        length++;
        x >>= 1;
    }
    return length;
}

/* int.to_bytes: the strict raises match CPython's words exactly. The
   byte order string arrives at run time so a bad one raises the
   ValueError instead of fencing at compile time. */
/* bytes.hex is two lowercase digits per byte, no separator. */
void ps_buf_hex(int64_t n, const char *p, PsBuf *out) {
    static const char digits[] = "0123456789abcdef";
    char *q = malloc((size_t)(n * 2) + 1);
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        q[i * 2] = digits[c >> 4];
        q[i * 2 + 1] = digits[c & 0xF];
    }
    ps_buf_copy(out, q, n * 2);
    free(q);
}

/* float.hex is the exact binary decomposition: the leading digit is
   the implicit bit, thirteen hex digits are the raw mantissa field,
   and the exponent is the unbiased power. inf and nan print bare. */
void ps_float_hex(double x, PsBuf *out) {
    static const char digits[] = "0123456789abcdef";
    char buf[64];
    uint64_t bits;
    memcpy(&bits, &x, 8);
    if (isnan(x)) {
        ps_buf_copy(out, "nan", 3);
        return;
    }
    int64_t at = 0;
    if (bits >> 63) {
        buf[at++] = '-';
    }
    if (isinf(x)) {
        memcpy(buf + at, "inf", 3);
        ps_buf_copy(out, buf, (int64_t)(at + 3));
        return;
    }
    uint64_t mantissa = bits & 0xFFFFFFFFFFFFFULL;
    int biased = (int)((bits >> 52) & 0x7FF);
    if (biased == 0 && mantissa == 0) {
        memcpy(buf + at, "0x0.0p+0", 8);
        ps_buf_copy(out, buf, (int64_t)(at + 8));
        return;
    }
    buf[at++] = '0';
    buf[at++] = 'x';
    buf[at++] = biased ? '1' : '0';
    buf[at++] = '.';
    for (int i = 12; i >= 0; i--) {
        buf[at++] = digits[(mantissa >> (i * 4)) & 0xF];
    }
    buf[at++] = 'p';
    int exponent = biased ? biased - 1023 : -1022;
    if (exponent >= 0) {
        buf[at++] = '+';
    } else {
        buf[at++] = '-';
        exponent = -exponent;
    }
    char num[8];
    int nn = 0;
    do {
        num[nn++] = digits[exponent % 10];
        exponent /= 10;
    } while (exponent);
    while (nn) {
        buf[at++] = num[--nn];
    }
    ps_buf_copy(out, buf, at);
}

/* int.as_integer_ratio is (n, 1): the pair writes as two contiguous
   int64 fields, the scalar tuple layout. */
/* float.as_integer_ratio: exact binary decomposition reduced by the
   trailing zeros. int64 bounds the outcome: huge magnitudes overflow
   the numerator, tiny ones the denominator, where CPython's bignums
   never fail - the ledgered divergence. */
void ps_float_ratio(double x, int64_t *out_) {
    /* The pair is the two fields of the synthetic ratio tuple, whose record
       heads with the rc word (slice (a) of the step-3 layout program):
       the contiguous int64 fields start one word in. */
    int64_t *out = (int64_t *)((char *)out_ + 8);
    if (x != x) {
        ps_raise_cstr(PS_VALUEERROR, "cannot convert NaN to integer ratio");
    }
    if (isinf(x)) {
        ps_raise_cstr(PS_OVERFLOWERROR, "cannot convert Infinity to integer ratio");
    }
    if (x == 0.0) {
        out[0] = 0;
        out[1] = 1;
        return;
    }
    uint64_t bits;
    memcpy(&bits, &x, 8);
    int biased = (int)((bits >> 52) & 0x7FF);
    uint64_t m = bits & 0xFFFFFFFFFFFFFULL;
    int e;
    if (biased) {
        m |= 0x10000000000000ULL;
        e = biased - 1075;
    } else {
        e = -1074;
    }
    int64_t sign = (bits >> 63) ? -1 : 1;
    if (e >= 0) {
        /* num = m << e must fit */
        int mbits = 0;
        uint64_t t = m;
        while (t) {
            mbits++;
            t >>= 1;
        }
        if (mbits + e > 63) {
            ps_raise_cstr(PS_OVERFLOWERROR, "float ratio exceeds the int64 range");
        }
        out[0] = sign * (int64_t)(m << e);
        out[1] = 1;
        return;
    }
    int shift = -e;
    int tz = 0;
    while (tz < 63 && ((m >> tz) & 1) == 0) {
        tz++;
    }
    int reduce = tz < shift ? tz : shift;
    m >>= reduce;
    shift -= reduce;
    /* the numerator is at most 53 bits after the reduction; the bound is
       the denominator's power of two */
    if (shift > 62) {
        ps_raise_cstr(PS_OVERFLOWERROR, "float ratio exceeds the int64 range");
    }
    out[0] = sign * (int64_t)m;
    out[1] = 1LL << shift;
}

void ps_int_ratio(int64_t v, int64_t *out_) {
    /* Same rc-first shift as ps_float_ratio. */
    int64_t *out = (int64_t *)((char *)out_ + 8);
    out[0] = v;
    out[1] = 1;
}

void ps_int_to_bytes(int64_t value, int64_t length, int64_t blen, const char *bp, int64_t sgn, PsBuf *out) {
    if (length < 0) {
        ps_raise_cstr(PS_VALUEERROR, "length argument must be non-negative");
    }
    int big;
    if (blen == 3 && memcmp(bp, "big", 3) == 0) {
        big = 1;
    } else if (blen == 6 && memcmp(bp, "little", 6) == 0) {
        big = 0;
    } else {
        ps_raise_cstr(PS_VALUEERROR, "byteorder must be either 'little' or 'big'");
        return;
    }
    if (!sgn && value < 0) {
        ps_raise_cstr(PS_OVERFLOWERROR, "can't convert negative int to unsigned");
    }
    /* the range check: past eight bytes every int64 fits */
    if (length < 8) {
        int bits = (int)(length * 8);
        if (sgn) {
            if (bits == 0 ? value != 0 : value >= (1LL << (bits - 1)) || value < -(1LL << (bits - 1))) {
                ps_raise_cstr(PS_OVERFLOWERROR, "int too big to convert");
            }
        } else {
            if (bits == 0 ? value != 0 : (uint64_t)value >= (1ULL << bits)) {
                ps_raise_cstr(PS_OVERFLOWERROR, "int too big to convert");
            }
        }
    }
    char *q = malloc((size_t)(length) + 1);
    uint64_t uv = (uint64_t)value;
    for (int64_t i = 0; i < length; i++) {
        char byte = (char)((uv >> (8 * i)) & 0xFF);
        if (big) {
            q[length - 1 - i] = byte;
        } else {
            q[i] = byte;
        }
    }
    q[length] = 0;
    ps_buf_copy(out, q, length);
    free(q);
}

/* int.from_bytes: the inverse accumulation of to_bytes, byteorder validated
   with the same words. The exact range is eight bytes; past it the value
   needs arbitrary precision, so the accumulation wraps the way the rest of
   the int64 arithmetic does (documented). signed=True reads the two's
   complement interpretation: for fewer than eight bytes the sign bit sits
   inside the accumulated value and the bias subtracts; at eight the bit
   pattern already is the signed value. */
int64_t ps_int_frombytes(int64_t blen, const char *b, int64_t olen, const char *order, int64_t sgn) {
    int big;
    if (olen == 3 && memcmp(order, "big", 3) == 0) {
        big = 1;
    } else if (olen == 6 && memcmp(order, "little", 6) == 0) {
        big = 0;
    } else {
        ps_raise_cstr(PS_VALUEERROR, "byteorder must be either 'little' or 'big'");
        return 0;
    }
    uint64_t acc = 0;
    for (int64_t i = 0; i < blen; i++) {
        unsigned char byte = (unsigned char)(big ? b[i] : b[blen - 1 - i]);
        acc = (acc << 8) | byte;
    }
    if (sgn && blen > 0 && blen < 8) {
        uint64_t sign_bit = 1ULL << (8 * blen - 1);
        if (acc & sign_bit) {
            return (int64_t)(acc - (sign_bit << 1));
        }
    }
    return (int64_t)acc;
}

/* zip(strict=True): the post-loop length verification. The lowering hands
   the lengths of every source as a list of int once the loop ends - the
   exact point CPython's check runs, the exhaustion of the shortest. The
   message table is positional: the first shorter argument is the subject
   when a longer one precedes it, the first longer argument is the subject
   otherwise, and the base compresses the consecutive equal-length run into
   the hyphenated range CPython spells. */
void ps_zip_strict_verify(PsSeq *lens, int64_t flag) {
    if (!flag) {
        return;
    }
    int64_t n = lens->len;
    int64_t minlen = -1;
    int64_t stop = -1;
    int equal = 1;
    for (int64_t i = 0; i < n; i++) {
        int64_t len = *(int64_t *)ps_cell(lens, i);
        if (minlen < 0 || len < minlen) {
            minlen = len;
        }
    }
    for (int64_t i = 0; i < n; i++) {
        if (*(int64_t *)ps_cell(lens, i) != minlen) {
            equal = 0;
            break;
        }
    }
    if (equal) {
        return;
    }
    for (int64_t i = 0; i < n; i++) {
        if (*(int64_t *)ps_cell(lens, i) == minlen) {
            stop = i;
            break;
        }
    }
    /* the base run: the consecutive equal-minimal iterators starting at stop */
    int64_t run_end = stop;
    while (run_end + 1 < n && *(int64_t *)ps_cell(lens, run_end + 1) == minlen) {
        run_end++;
    }
    char msg[256];
    for (int64_t j = 0; j < n; j++) {
        int64_t len = *(int64_t *)ps_cell(lens, j);
        if (len == minlen) {
            continue;
        }
        if (j < stop) {
            if (stop == 1) {
                snprintf(msg, sizeof(msg), "zip() argument %lld is shorter than argument 1", (long long)(stop + 1));
            } else {
                snprintf(
                    msg,
                    sizeof(msg),
                    "zip() argument %lld is shorter than arguments 1-%lld",
                    (long long)(stop + 1),
                    (long long)stop
                );
            }
        } else {
            if (run_end == stop) {
                snprintf(
                    msg, sizeof(msg), "zip() argument %lld is longer than argument %lld", (long long)(j + 1), (long long)(stop + 1)
                );
            } else {
                snprintf(
                    msg,
                    sizeof(msg),
                    "zip() argument %lld is longer than arguments %lld-%lld",
                    (long long)(j + 1),
                    (long long)(stop + 1),
                    (long long)(run_end + 1)
                );
            }
        }
        ps_raise_cstr(PS_VALUE, msg);
    }
}

int64_t ps_int_is_integer(int64_t v) {
    (void)v;
    return 1;
}

/* float.is_integer answers false for inf and nan; past 2^53 every double
   is integral by construction, and below it the truncation decides. */
int64_t ps_float_is_integer(double x) {
    if (isnan(x) || isinf(x)) {
        return 0;
    }
    if (x >= 9007199254740992.0 || x <= -9007199254740992.0) {
        return 1;
    }
    return x == trunc(x) ? 1 : 0;
}

int64_t ps_seq_index_i64(PsSeq *s, int64_t needle) {
    int64_t i;
    for (i = 0; i < s->len; i++) {
        if (*(int64_t *)ps_cell(s, i) == needle) {
            return i;
        }
    }
    ps_raise_code(PS_VALUE);
}

int64_t ps_seq_index_f64(PsSeq *s, double needle) {
    int64_t i;
    for (i = 0; i < s->len; i++) {
        if (*(double *)ps_cell(s, i) == needle) {
            return i;
        }
    }
    ps_raise_code(PS_VALUE);
}

int64_t ps_seq_index_buf(PsSeq *s, int64_t n, char *p) {
    int64_t i;
    for (i = 0; i < s->len; i++) {
        PsBuf *cell = (PsBuf *)ps_cell(s, i);
        if (cell->len == n && (n == 0 || memcmp(cell->data, p, (size_t)n) == 0)) {
            return i;
        }
    }
    ps_raise_code(PS_VALUE);
}

int64_t ps_seq_count_i64(PsSeq *s, int64_t needle) {
    int64_t i, hits = 0;
    for (i = 0; i < s->len; i++) {
        if (*(int64_t *)ps_cell(s, i) == needle) {
            hits++;
        }
    }
    return hits;
}

int64_t ps_seq_count_f64(PsSeq *s, double needle) {
    int64_t i, hits = 0;
    for (i = 0; i < s->len; i++) {
        if (*(double *)ps_cell(s, i) == needle) {
            hits++;
        }
    }
    return hits;
}

int64_t ps_seq_count_buf(PsSeq *s, int64_t n, char *p) {
    int64_t i, hits = 0;
    for (i = 0; i < s->len; i++) {
        PsBuf *cell = (PsBuf *)ps_cell(s, i);
        if (cell->len == n && (n == 0 || memcmp(cell->data, p, (size_t)n) == 0)) {
            hits++;
        }
    }
    return hits;
}

static void ps_seq_drop(PsSeq *s, int64_t i) {
    memmove(ps_cell(s, i), ps_cell(s, i + 1), (size_t)(s->len - i - 1) * (size_t)s->elem);
    s->len -= 1;
    ps_seq_index_invalidate(s);
}

void ps_seq_remove_i64(PsSeq *s, int64_t needle) {
    ps_seq_drop(s, ps_seq_index_i64(s, needle));
}

void ps_seq_remove_f64(PsSeq *s, double needle) {
    ps_seq_drop(s, ps_seq_index_f64(s, needle));
}

void ps_seq_remove_buf(PsSeq *s, int64_t n, char *p) {
    int64_t i = ps_seq_index_buf(s, n, p);
    char *old = (char *)((PsBuf *)ps_cell(s, i))->data;
    ps_seq_drop(s, i);
    ps_rt_str_release(old);
}

/* dict core (R1) */

void ps_map_del(PsMap *m, void *key) {
    /* The lookup runs in ps_rt.c over the open-addressing index; the dead
       row keeps its place in the dense arrays, so the iteration order of the
       survivors is untouched and the delete stays O(1) amortized. */
    if (ps_map_delete(m, key) < 0) {
        ps_raise_code(PS_KEY);
    }
}

void ps_dict_first_key(PsMap *m, void *out) {
    /* The first key only: a full ps_dict_keys materialization is O(n) per
       call and `next(iter(d))` LRU-style eviction patterns pay it every
       step. ps_map_key_at(0) reuses the insertion-order walk (one order
       rebuild at most, then O(1) reads); the empty map clears the present
       flag so the lowering raises StopIteration. Layout: the optional
       record is {i1 tag, key} and an int or str key (the only key kinds
       the subset lowers) is 8-aligned, so the value sits one word behind
       the tag. The record is a class cell now: the rc word heads it
       (slice (a) of the step-3 layout program), so the tag sits at byte 8
       and the key at byte 16. */
    unsigned char *cells = (unsigned char *)out;
    if (m->len == 0) {
        memset(cells, 0, 9 + 8);
        return;
    }
    cells[8] = 1;
    ps_map_key_at(m, 0, cells + 16);
}

void ps_map_clear(PsMap *m) { ps_map_reset(m); }

void ps_map_update(PsMap *dst, PsMap *src) {
    int64_t i;
    if (dst->key_kind != src->key_kind || dst->key_size != src->key_size || dst->val_size != src->val_size) {
        ps_raise_cstr(PS_VALUE, "dict update layout mismatch");
    }
    char *key = malloc((size_t)src->key_size);
    char *val = malloc((size_t)src->val_size);
    if (key == NULL || val == NULL) {
        abort();
    }
    for (i = 0; i < src->len; i++) {
        ps_map_key_at(src, i, key);
        ps_map_val_at(src, i, val);
        if (src->key_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain((char *)((PsBuf *)key)->data);
        }
        if (src->val_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain((char *)((PsBuf *)val)->data);
        }
        if (src->val_kind == 2 && src->val_size == (int64_t)sizeof(void *)) {
            /* Composite-operation counting: the emission discipline cannot
               see inside a bulk update, so the helper itself retains each
               incoming shell (the destination's own reference) and routes
               through the owning-object put, which ends any replaced
               member's container reference. */
            void *shell = *(void **)val;
            if (shell != NULL) {
                ps_obj_retain(shell);
            }
            ps_map_put_owning_obj(dst, key, val);
        } else {
            ps_map_put_owning(dst, key, val);
        }
    }
    free(key);
    free(val);
}

PsSeq *ps_dict_values(PsMap *m) {
    /* Str values are the counted members; shell values stay kind 0 because
       the copy does not retain them (the shell-valued dicts are outside
       the counting lane until the retention lands). */
    int32_t vkind = m->val_size == (int64_t)sizeof(PsBuf) ? 1 : 0;
    PsSeq *seq = ps_seq_new_k(m->val_size, m->len, vkind);
    for (int64_t i = 0; i < m->len; i++) {
        char *cell = (char *)ps_cell(seq, i);
        ps_map_val_at(m, i, cell);
        if (m->val_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain((char *)((PsBuf *)cell)->data);
        }
    }
    return seq;
}

/* seq of {key, val} tuple objects: each cell is a pointer to a heap tuple
   (key at offset 0, val at voff, object size csize), matching the pointer
   layout ps_re_findall_groups uses for list[tuple]. */
PsSeq *ps_dict_items(PsMap *m, int64_t voff, int64_t csize, int64_t koff) {
    PsSeq *seq = ps_seq_new((int64_t)sizeof(void *), m->len);
    for (int64_t i = 0; i < m->len; i++) {
        char *tup = malloc((size_t)csize);
        if (tup == NULL) {
            abort();
        }
        ps_map_key_at(m, i, tup + koff);
        ps_map_val_at(m, i, tup + voff);
        if (m->key_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain((char *)((PsBuf *)(tup + koff))->data);
        }
        if (m->val_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain((char *)((PsBuf *)(tup + voff))->data);
        }
        *(void **)ps_cell(seq, i) = tup;
    }
    return seq;
}

/* str tier-2 (R3): the shared predicates walk code points (S3).

   The ASCII bytes decide on the bytewise tables above. Anything above
   0x7F that the case tables (ps_case.c, the Cased flag) or the digit
   and space families cannot answer raises at run time with a message
   naming the predicate and the code point: the Unicode category tables
   are S4's data, and a wrong answer is worse than a loud stop. The
   ASCII output of a program that never mixes the ranges is unchanged. */

/* The six ASCII whitespace bytes (bytes.strip, bytes.split). */
static int ps_isspace_ascii(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f';
}

static int ps_ws(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f' || c == 0x1c ||
           c == 0x1d || c == 0x1e || c == 0x1f || c == 0x85 || c == 0xa0;
}

static int ps_isdig(unsigned char c) { return c >= '0' && c <= '9'; }
static int ps_islo(unsigned char c) { return (c >= 'a' && c <= 'z') || (c >= 0xe0 && c <= 0xfe && c != 0xf7); }
static int ps_isup(unsigned char c) { return (c >= 'A' && c <= 'Z') || (c >= 0xc0 && c <= 0xde && c != 0xd7); }
static int ps_isalpha2(unsigned char c) { return ps_islo(c) || ps_isup(c); }
static int ps_isalnum2(unsigned char c) { return ps_isalpha2(c) || ps_isdig(c); }

/* Walk the UTF-8 buffer, yielding each code point to step. Step returns 1
   for a satisfied member, 0 for a satisfied non-member and -1 to stop the
   walk with the predicate's "needs the Unicode tables" answer (the raise
   already happened inside step, so the walk just unwinds). */
static int64_t ps_pred_walk(int64_t n, const char *p, int64_t (*step)(uint32_t)) {
    int64_t i = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        int w = ps_utf8_len(c);
        uint32_t cp = c;
        if (w > 1 && i + w <= n) {
            cp = c & (0xFF >> (w + 1));
            for (int k = 1; k < w; k++) {
                cp = (cp << 6) | ((unsigned char)p[i + k] & 0x3F);
            }
        }
        int verdict = step(cp);
        if (verdict < 0) {
            return -1;
        }
        if (verdict == 0) {
            return 0;
        }
        i += w;
    }
    return 1;
}

/* The named fence for a code point the ASCII tables cannot classify.
   The predicate and the code point go into the message, so the fence is
   attributable in a traceback. S4 (the category tables) deletes these. */
__attribute__((noreturn)) static void ps_pred_unicode_fence(const char *name, uint32_t cp) {
    char msg[96];
    snprintf(msg, sizeof msg, "%s needs the Unicode category tables (S4) for U+%04X", name, (unsigned)cp);
    ps_raise_cstr(PS_NOTIMPLEMENTEDERROR, msg);
}

/* Decode one code point at the cursor, the same walk the predicate
   scans share. Returns the width in width_out. */
static uint32_t ps_pred_decode(const char *p, int64_t i, int64_t n, int *width_out) {
    unsigned char c = (unsigned char)p[i];
    int w = ps_utf8_len(c);
    uint32_t cp = c;
    if (w > 1 && i + w <= n) {
        cp = c & (0xFF >> (w + 1));
        for (int k = 1; k < w; k++) {
            cp = (cp << 6) | ((unsigned char)p[i + k] & 0x3F);
        }
    }
    *width_out = w;
    return cp;
}

/* The uppercase membership of one code point: the generated table for
   the whole range, the ASCII test inlined so the common case never
   searches. The table carries the ASCII rows too; the fast path is a
   cost answer, not a correctness one. */
static int ps_cp_upper(uint32_t cp) {
    if (cp < 0x80) {
        return ps_isup((unsigned char)cp);
    }
    return ps_unicode_in_upper(cp);
}

static int ps_cp_lower(uint32_t cp) {
    if (cp < 0x80) {
        return ps_islo((unsigned char)cp);
    }
    return ps_unicode_in_lower(cp);
}

/* Titlecase is the Lt category exactly; there is no Other_Titlecase
   property. The digraphs are their own family in the scans: CPython
   treats them as a violation of both isupper and islower, and as the
   word-start form in istitle. */
static int ps_cp_title(uint32_t cp) {
    uint16_t packed = ps_unicode_cat_packed(cp);
    return (char)(packed >> 8) == 'L' && (char)packed == 't';
}

/* The digit, decimal and numeric questions are the table memberships
   CPython defines them by: decimal is the Nd category, digit adds the
   other-digit characters, numeric every character with a numeric value
   (issue #1591). The ASCII fast path answers all three the same way:
   the ASCII digits are the only ASCII members of any of the tables. */
static int64_t ps_pred_digit_step(uint32_t cp) {
    if (cp < 0x80) {
        return ps_isdig((unsigned char)cp);
    }
    return ps_unicode_in_digit(cp);
}

static int64_t ps_pred_decimal_step(uint32_t cp) {
    if (cp < 0x80) {
        return ps_isdig((unsigned char)cp);
    }
    return ps_unicode_in_decimal(cp);
}

static int64_t ps_pred_numeric_step(uint32_t cp) {
    if (cp < 0x80) {
        return ps_isdig((unsigned char)cp);
    }
    return ps_unicode_in_numeric(cp);
}

/* The general category's first letter answers the alpha and alnum
   questions exactly the way CPython's category lookup does: every L is
   a letter and every N is a number, so the S4 fence these steps used to
   raise is gone (issue #1591). */
static int64_t ps_pred_alpha_step(uint32_t cp) {
    if (cp < 0x80) {
        return ps_isalpha2((unsigned char)cp);
    }
    return (ps_unicode_cat_packed(cp) >> 8) == 'L' ? 1 : 0;
}

static int64_t ps_pred_alnum_step(uint32_t cp) {
    if (cp < 0x80) {
        return ps_isalnum2((unsigned char)cp);
    }
    char group = (char)(ps_unicode_cat_packed(cp) >> 8);
    return group == 'L' || group == 'N' ? 1 : 0;
}

static int64_t ps_pred_space_step(uint32_t cp) {
    if (cp < 0x80) {
        return cp == ' ' || cp == '\t' || cp == '\n' || cp == '\r' || cp == '\v' || cp == '\f';
    }
    /* The Unicode whitespace property over the non-ASCII space is the
       separator categories plus U+0085, the next-line control. */
    if (cp == 0x85) {
        return 1;
    }
    return (ps_unicode_cat_packed(cp) >> 8) == 'Z' ? 1 : 0;
}

/* The shared body of the six predicates: empty is False, every code point
   must satisfy the family, and at least one must be cased where the
   predicate demands it (upper/lower). */
static int64_t ps_pred_run(int64_t n, const char *p, const char *name, int64_t (*step)(uint32_t), int need_cased) {
    if (n == 0) {
        return 0;
    }
    int64_t result = ps_pred_walk(n, p, step);
    if (result <= 0) {
        return result < 0 ? need_cased : 0;
    }
    if (need_cased) {
        /* Any cased member proves the "at least one cased" half; the walk
           already proved no code point failed the family. */
        int64_t i = 0;
        while (i < n) {
            unsigned char c = (unsigned char)p[i];
            int w = ps_utf8_len(c);
            uint32_t cp = c;
            if (w > 1 && i + w <= n) {
                cp = c & (0xFF >> (w + 1));
                for (int k = 1; k < w; k++) {
                    cp = (cp << 6) | ((unsigned char)p[i + k] & 0x3F);
                }
            }
            if (cp < 0x80) {
                if (ps_islo((unsigned char)cp) || ps_isup((unsigned char)cp)) {
                    return 1;
                }
            } else if (ps_str_cased(cp)) {
                return 1;
            }
            i += w;
        }
        return 0;
    }
    (void)name;
    return 1;
}

int64_t ps_str_isdigit(int64_t n, const char *p) {
    return ps_pred_run(n, p, "isdigit", ps_pred_digit_step, 0);
}

int64_t ps_str_isdecimal(int64_t n, const char *p) {
    return ps_pred_run(n, p, "isdecimal", ps_pred_decimal_step, 0);
}

int64_t ps_str_isnumeric(int64_t n, const char *p) {
    return ps_pred_run(n, p, "isnumeric", ps_pred_numeric_step, 0);
}

/* Printable is the complement of the other and separator categories:
   everything C (control, format, surrogate, private use, unassigned) and
   everything Z (space, line and paragraph separators) is not printable,
   with U+0020 the one exception, the ordinary space. The unassigned code
   points are Cn, which the packed table stores as zero, so a zero lookup
   is a non-printable answer too. Unlike the family predicates the empty
   string is printable, so the walk runs without the empty guard. */
static int64_t ps_pred_printable_step(uint32_t cp) {
    if (cp < 0x80) {
        return cp >= 0x20 && cp < 0x7F ? 1 : 0;
    }
    uint16_t packed = ps_unicode_cat_packed(cp);
    if (packed == 0) {
        return 0;
    }
    char group = (char)(packed >> 8);
    return group == 'C' || group == 'Z' ? 0 : 1;
}

int64_t ps_str_isprintable(int64_t n, const char *p) {
    if (n == 0) {
        return 1;
    }
    int64_t result = ps_pred_walk(n, p, ps_pred_printable_step);
    return result > 0 ? 1 : 0;
}

/* Titlecase is a positional question the family walk cannot ask, so it
   decodes the string itself, the way CPython's scan does: an uppercase
   or titlecase letter must start a word (the previous code point
   uncased), a lowercase letter must continue one, and at least one
   cased code point must appear at all. Titlecase is the Lt category
   exactly; there is no Other_Titlecase property. */
int64_t ps_str_istitle(int64_t n, const char *p) {
    int previous_is_cased = 0;
    int cased = 0;
    int64_t i = 0;
    while (i < n) {
        int w;
        uint32_t cp = ps_pred_decode(p, i, n, &w);
        int up = ps_cp_upper(cp);
        int lo = ps_cp_lower(cp);
        int tl = ps_cp_title(cp);
        if (up || tl) {
            if (previous_is_cased) {
                return 0;
            }
            previous_is_cased = 1;
            cased = 1;
        } else if (lo) {
            if (!previous_is_cased) {
                return 0;
            }
            previous_is_cased = 1;
            cased = 1;
        } else {
            previous_is_cased = 0;
        }
        i += w;
    }
    return cased;
}

int64_t ps_str_isalpha(int64_t n, const char *p) {
    return ps_pred_run(n, p, "isalpha", ps_pred_alpha_step, 0);
}

int64_t ps_str_isalnum(int64_t n, const char *p) {
    return ps_pred_run(n, p, "isalnum", ps_pred_alnum_step, 0);
}

int64_t ps_str_isspace(int64_t n, const char *p) {
    return ps_pred_run(n, p, "isspace", ps_pred_space_step, 0);
}

/* isupper and islower scan the way CPython does: the opposing family
   violates, the own family proves the casedness the answer needs, and
   every other code point - titlecase, modifier, uncased - passes
   through without an opinion. */
int64_t ps_str_isupper(int64_t n, const char *p) {
    int cased = 0;
    int64_t i = 0;
    while (i < n) {
        int w;
        uint32_t cp = ps_pred_decode(p, i, n, &w);
        if (ps_cp_lower(cp) || ps_cp_title(cp)) {
            return 0;
        }
        if (ps_cp_upper(cp)) {
            cased = 1;
        }
        i += w;
    }
    return cased;
}

int64_t ps_str_islower(int64_t n, const char *p) {
    int cased = 0;
    int64_t i = 0;
    while (i < n) {
        int w;
        uint32_t cp = ps_pred_decode(p, i, n, &w);
        if (ps_cp_upper(cp) || ps_cp_title(cp)) {
            return 0;
        }
        if (ps_cp_lower(cp)) {
            cased = 1;
        }
        i += w;
    }
    return cased;
}

/* isascii is decidable without the category tables: CPython answers True
   for the empty string and True exactly when every code point is below
   U+0080, which on UTF-8 bytes is "every byte below 0x80". */
int64_t ps_str_isascii(int64_t n, const char *p) {
    for (int64_t i = 0; i < n; i++) {
        if ((unsigned char)p[i] >= 0x80) {
            return 0;
        }
    }
    return 1;
}

int64_t ps_str_count(int64_t n, const char *p, int64_t sn, const char *sp) {
    int64_t i = 0, hits = 0;
    if (sn == 0) {
        /* CPython: the empty needle matches between code points, so the
           answer is the code-point count plus one (bytes between, plus the
           two ends, collapses to that). */
        return ps_str_nchars(n, p) + 1;
    }
    while (i + sn <= n) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            hits++;
            i += sn;
        } else {
            i += ps_utf8_len((unsigned char)p[i]);
        }
    }
    return hits;
}

int64_t ps_str_index(int64_t n, const char *p, int64_t sn, const char *sp) {
    int64_t i = 0;
    while (i + sn <= n) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            /* UTF-8 is self-synchronizing, so a byte match between valid
               strings can only land on a code-point boundary; the returned
               index is the code-point index. */
            return ps_str_nchars(i, p);
        }
        i += ps_utf8_len((unsigned char)p[i]);
    }
    ps_raise_cstr(PS_VALUE, "substring not found");
}

int64_t ps_str_rfind(int64_t n, const char *p, int64_t sn, const char *sp) {
    int64_t i;
    if (sn == 0) {
        return ps_str_nchars(n, p);
    }
    for (i = n - sn; i >= 0; i--) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return ps_str_nchars(i, p);
        }
    }
    return -1;
}

/* str.replace/bytes.replace with the count argument: at most maxcount
   replacements, the empty needle's insertions included. A negative
   maxcount is the uncapped form. */
static int64_t ps_slice_start(int64_t v, int64_t len) {
    if (v < 0) {
        v += len;
        if (v < 0) {
            v = 0;
        }
    }
    return v;
}
static int64_t ps_slice_end(int64_t v, int64_t len) {
    if (v < 0) {
        v += len;
        if (v < 0) {
            v = 0;
        }
    }
    if (v > len) {
        v = len;
    }
    return v;
}
static int64_t ps_cp_byte_offset(int64_t n, const char *p, int64_t i) {
    if (i == 0) {
        return 0;
    }
    int64_t at = 0;
    int64_t cps = 0;
    while (at < n && cps < i) {
        unsigned char c = (unsigned char)p[at];
        at += c < 0x80 ? 1 : c < 0xE0 ? 2 : c < 0xF0 ? 3 : 4;
        cps++;
    }
    return at;
}
int64_t ps_str_find_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t chars = ps_str_nchars(n, p);
    start = ps_slice_start(start, chars);
    end = ps_slice_end(end, chars);
    if (start > end) {
        return -1;
    }
    if (sn == 0) {
        return start;
    }
    int64_t b0 = ps_cp_byte_offset(n, p, start);
    int64_t b1 = ps_cp_byte_offset(n, p, end);
    for (int64_t i = b0; i + sn <= b1; i++) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return ps_str_nchars(i, p);
        }
    }
    return -1;
}
int64_t ps_str_rfind_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t chars = ps_str_nchars(n, p);
    start = ps_slice_start(start, chars);
    end = ps_slice_end(end, chars);
    if (start > end) {
        return -1;
    }
    int64_t b0 = ps_cp_byte_offset(n, p, start);
    int64_t b1 = ps_cp_byte_offset(n, p, end);
    if (sn == 0) {
        return end;
    }
    if (b1 - b0 < sn) {
        return -1;
    }
    for (int64_t i = b1 - sn; i >= b0; i--) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return ps_str_nchars(i, p);
        }
    }
    return -1;
}
int64_t ps_str_count_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t chars = ps_str_nchars(n, p);
    start = ps_slice_start(start, chars);
    end = ps_slice_end(end, chars);
    if (start > end) {
        return 0;
    }
    if (sn == 0) {
        return end - start + 1;
    }
    int64_t b0 = ps_cp_byte_offset(n, p, start);
    int64_t b1 = ps_cp_byte_offset(n, p, end);
    int64_t hits = 0;
    int64_t i = b0;
    while (i + sn <= b1) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            hits++;
            i += sn;
        } else {
            i += ps_utf8_len((unsigned char)p[i]);
        }
    }
    return hits;
}
int64_t ps_str_index_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t at = ps_str_find_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps_raise_cstr(PS_VALUE, "substring not found");
    }
    return at;
}
int64_t ps_str_rindex_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t at = ps_str_rfind_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps_raise_cstr(PS_VALUE, "substring not found");
    }
    return at;
}
int64_t ps_buf_index_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t at = ps_buf_find_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps_raise_cstr(PS_VALUE, "subsection not found");
    }
    return at;
}
int64_t ps_buf_rindex_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    int64_t at = ps_buf_rfind_range(n, p, sn, sp, start, end);
    if (at < 0) {
        ps_raise_cstr(PS_VALUE, "subsection not found");
    }
    return at;
}
int64_t ps_buf_find_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    start = ps_slice_start(start, n);
    end = ps_slice_end(end, n);
    if (start > end) {
        return -1;
    }
    if (sn == 0) {
        return start;
    }
    for (int64_t i = start; i + sn <= end; i++) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return i;
        }
    }
    return -1;
}
int64_t ps_buf_rfind_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    start = ps_slice_start(start, n);
    end = ps_slice_end(end, n);
    if (start > end) {
        return -1;
    }
    if (sn == 0) {
        return end;
    }
    if (end - start < sn) {
        return -1;
    }
    for (int64_t i = end - sn; i >= start; i--) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return i;
        }
    }
    return -1;
}
int64_t ps_buf_count_range(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start, int64_t end) {
    start = ps_slice_start(start, n);
    end = ps_slice_end(end, n);
    if (start > end) {
        return 0;
    }
    if (sn == 0) {
        return end - start + 1;
    }
    int64_t hits = 0;
    int64_t i = start;
    while (i + sn <= end) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            hits++;
            i += sn;
        } else {
            i++;
        }
    }
    return hits;
}

void ps_str_replace_count(int64_t n, const char *p, int64_t on, const char *op, int64_t nn, const char *np, int64_t maxcount, PsBuf *out) {
    if (maxcount == 0) {
        ps_buf_copy(out, p, n);
        return;
    }
    if (on == 0) {
        int64_t slots = n + 1;
        int64_t reps = maxcount < 0 || maxcount > slots ? slots : maxcount;
        int64_t total = reps * nn + n;
        char *q = ps_str_backing((int64_t)(total));
        if (q == NULL) {
            abort();
        }
        char *w = q;
        int64_t done = 0;
        for (int64_t i = 0; i < n; i++) {
            if (done < reps) {
                if (nn > 0) {
                    memcpy(w, np, (size_t)nn);
                    w += nn;
                }
                done++;
            }
            *w++ = p[i];
        }
        if (done < reps) {
            if (nn > 0) {
                memcpy(w, np, (size_t)nn);
                w += nn;
            }
        }
        *w = '\0';
        out->len = total;
        out->data = q;
        return;
    }
    int64_t count = 0;
    for (int64_t i = 0; i + on <= n;) {
        if (memcmp(p + i, op, (size_t)on) == 0) {
            count++;
            i += on;
            if (maxcount >= 0 && count >= maxcount) {
                break;
            }
        } else {
            i++;
        }
    }
    int64_t total = n + count * (nn - on);
    if (total < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    char *q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    char *w = q;
    int64_t done = 0;
    for (int64_t i = 0; i < n;) {
        if (done < count && i + on <= n && memcmp(p + i, op, (size_t)on) == 0) {
            if (nn > 0) {
                memcpy(w, np, (size_t)nn);
                w += nn;
            }
            done++;
            i += on;
        } else {
            *w++ = p[i++];
        }
    }
    *w = '\0';
    out->len = total;
    out->data = q;
}

/* strip/lstrip/rstrip with a chars argument: the argument is a SET of
   code points, not a substring. The str scan decodes the edge code point
   and tests membership against the chars set decoded the same way; the
   bytes scan tests byte membership. An empty chars set strips nothing. */
static int ps_chars_has_cp(int64_t cn, const char *cp, uint32_t want) {
    int64_t i = 0;
    while (i < cn) {
        unsigned char c = (unsigned char)cp[i];
        if (c < 0x80) {
            if ((uint32_t)c == want) {
                return 1;
            }
            i += 1;
            continue;
        }
        int w = c < 0xE0 ? 2 : c < 0xF0 ? 3 : 4;
        uint32_t u = c & (0xFF >> (w + 1));
        for (int k = 1; k < w; k++) {
            u = (u << 6) | ((unsigned char)cp[i + k] & 0x3F);
        }
        if (u == want) {
            return 1;
        }
        i += w;
    }
    return 0;
}

void ps_str_strip_chars(int64_t n, const char *p, int64_t cn, const char *cp, int64_t which, PsBuf *out) {
    int64_t i = 0;
    int64_t j = n;
    if (which != 2) {
        while (i < j) {
            unsigned char c = (unsigned char)p[i];
            int w = c < 0x80 ? 1 : c < 0xE0 ? 2 : c < 0xF0 ? 3 : 4;
            uint32_t u = c;
            if (w > 1) {
                u = c & (0xFF >> (w + 1));
                for (int k = 1; k < w; k++) {
                    u = (u << 6) | ((unsigned char)p[i + k] & 0x3F);
                }
            }
            if (!ps_chars_has_cp(cn, cp, u)) {
                break;
            }
            i += w;
        }
    }
    if (which != 1) {
        while (j > i) {
            /* Scan back to the lead byte of the final code point. */
            int64_t lead = j - 1;
            while (lead > i && ((unsigned char)p[lead] & 0xC0) == 0x80) {
                lead--;
            }
            unsigned char c = (unsigned char)p[lead];
            int w = c < 0x80 ? 1 : c < 0xE0 ? 2 : c < 0xF0 ? 3 : 4;
            uint32_t u = c;
            if (w > 1) {
                u = c & (0xFF >> (w + 1));
                for (int k = 1; k < w; k++) {
                    u = (u << 6) | ((unsigned char)p[lead + k] & 0x3F);
                }
            }
            if (!ps_chars_has_cp(cn, cp, u)) {
                break;
            }
            j = lead;
        }
    }
    ps_buf_copy(out, p + i, j - i);
}

void ps_buf_strip_chars(int64_t n, const char *p, int64_t cn, const char *cp, int64_t which, PsBuf *out) {
    int64_t i = 0;
    int64_t j = n;
    if (which != 2) {
        while (i < j && memchr(cp, (unsigned char)p[i], (size_t)cn) != NULL) {
            i++;
        }
    }
    if (which != 1) {
        while (j > i && memchr(cp, (unsigned char)p[j - 1], (size_t)cn) != NULL) {
            j--;
        }
    }
    ps_buf_copy(out, p + i, j - i);
}

/* bytes forms of the search helpers (#1424): one index is one byte, so the
   scan runs over n directly and the returned offset needs no code-point
   conversion. The empty needle matches between bytes (len + 1 for count). */
int64_t ps_buf_find_from(int64_t n, const char *p, int64_t sn, const char *sp, int64_t start) {
    if (start < 0) {
        start += n;
        if (start < 0) {
            start = 0;
        }
    }
    if (start > n) {
        return -1;
    }
    if (sn == 0) {
        return start;
    }
    if (sn > n - start) {
        return -1;
    }
    for (int64_t i = start; i + sn <= n; i++) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return i;
        }
    }
    return -1;
}

/* bytes.index: find from the start, raising where find answers -1. */
int64_t ps_buf_index(int64_t n, const char *p, int64_t sn, const char *sp) {
    int64_t at = ps_buf_find_from(n, p, sn, sp, 0);
    if (at < 0) {
        ps_raise_cstr(PS_VALUE, "subsection not found");
    }
    return at;
}

int64_t ps_buf_rfind(int64_t n, const char *p, int64_t sn, const char *sp) {
    if (sn == 0) {
        return n;
    }
    for (int64_t i = n - sn; i >= 0; i--) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return i;
        }
    }
    return -1;
}

/* bytes.rindex: scan from the end, raising where rfind answers -1. */
int64_t ps_buf_rindex(int64_t n, const char *p, int64_t sn, const char *sp) {
    int64_t at = ps_buf_rfind(n, p, sn, sp);
    if (at < 0) {
        ps_raise_cstr(PS_VALUE, "subsection not found");
    }
    return at;
}

/* str.rindex: scan from the end in bytes, answer the code-point index,
   raising where rfind answers -1. */
int64_t ps_str_rindex(int64_t n, const char *p, int64_t sn, const char *sp) {
    if (sn == 0) {
        return ps_str_nchars(n, p);
    }
    for (int64_t i = n - sn; i >= 0; i--) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            return ps_str_nchars(i, p);
        }
    }
    ps_raise_cstr(PS_VALUE, "substring not found");
}

int64_t ps_buf_count(int64_t n, const char *p, int64_t sn, const char *sp) {
    int64_t hits = 0;
    if (sn == 0) {
        return n + 1;
    }
    int64_t i = 0;
    while (i + sn <= n) {
        if (memcmp(p + i, sp, (size_t)sn) == 0) {
            hits++;
            i += sn;
        } else {
            i++;
        }
    }
    return hits;
}

/* The bytes predicates are ASCII-only per CPython: a high byte is simply
   not alpha/alnum/space/cased, and empty is False. */
static int64_t ps_buf_pred(int64_t n, const char *p, int kind) {
    if (n == 0) {
        return 0;
    }
    int cased = 0;
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        int ok = 0;
        int is_cased = 0;
        switch (kind) {
        case 0: /* isalpha */
            ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
            break;
        case 1: /* isalnum */
            ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9');
            break;
        case 2: /* isspace */
            ok = c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f';
            break;
        case 5: /* isdigit: bytes answers the ASCII test no matter what the
                   str tables say about the Latin-1 superscripts (#1424). */
            ok = c >= '0' && c <= '9';
            break;
        case 3: /* isupper */
            ok = (c >= 'a' && c <= 'z') ? 0 : ((c >= 'A' && c <= 'Z') ? 1 : 2);
            is_cased = c >= 'a' && c <= 'z';
            break;
        default: /* islower */
            ok = (c >= 'A' && c <= 'Z') ? 0 : ((c >= 'a' && c <= 'z') ? 1 : 2);
            is_cased = c >= 'A' && c <= 'Z';
            break;
        }
        if (kind < 3 || kind == 5) {
            if (!ok) {
                return 0;
            }
        } else if (ok == 0) {
            return 0;
        } else if (ok == 1) {
            cased = 1;
        }
        (void)is_cased;
    }
    if (kind >= 3 && kind != 5 && !cased) {
        return 0;
    }
    return 1;
}

int64_t ps_buf_isdigit(int64_t n, const char *p) {
    return ps_buf_pred(n, p, 5);
}

int64_t ps_buf_isalpha(int64_t n, const char *p) {
    return ps_buf_pred(n, p, 0);
}

int64_t ps_buf_isalnum(int64_t n, const char *p) {
    return ps_buf_pred(n, p, 1);
}

int64_t ps_buf_isspace(int64_t n, const char *p) {
    return ps_buf_pred(n, p, 2);
}

int64_t ps_buf_isupper(int64_t n, const char *p) {
    return ps_buf_pred(n, p, 3);
}

int64_t ps_buf_islower(int64_t n, const char *p) {
    return ps_buf_pred(n, p, 4);
}

/* bytes.upper / bytes.lower: only ASCII letters move; every other byte
   copies through (#1424). */
void ps_buf_upper(int64_t n, const char *p, PsBuf *out) {
    char *q = ps_str_backing((int64_t)(n));
    if (q == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        q[i] = (char)(c >= 'a' && c <= 'z' ? c - 32 : c);
    }
    q[n] = '\0';
    out->len = n;
    out->data = q;
}

void ps_buf_lower(int64_t n, const char *p, PsBuf *out) {
    char *q = ps_str_backing((int64_t)(n));
    if (q == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        q[i] = (char)(c >= 'A' && c <= 'Z' ? c + 32 : c);
    }
    q[n] = '\0';
    out->len = n;
    out->data = q;
}


/* word scanner: fills lo/hi with word bounds. ascii=1 restricts whitespace
   to the six ASCII bytes (bytes.split); ascii=0 adds the str whitespace set. */
static int64_t ps_scan_words(int64_t n, const char *p, int64_t *lo, int64_t *hi, int ascii) {
    int64_t i = 0, count = 0;
    while (i < n) {
        int64_t j;
        unsigned char c = (unsigned char)p[i];
        int space = ascii ? (c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f')
                          : ps_ws(c);
        if (space) {
            i++;
            continue;
        }
        j = i + 1;
        while (j < n) {
            unsigned char d = (unsigned char)p[j];
            int gap = ascii ? (d == ' ' || d == '\t' || d == '\n' || d == '\r' || d == '\v' || d == '\f')
                            : ps_ws(d);
            if (gap) {
                break;
            }
            j++;
        }
        lo[count] = i;
        hi[count] = j;
        count++;
        i = j;
    }
    return count;
}

/* generic split driver. mode 0 = separator (str/bytes same), 1 = str
   whitespace, 2 = bytes whitespace. right = rsplit. maxsplit < 0 unlimited. */
PsSeq *ps_str_split_m(
    int64_t n, const char *p, int64_t sn, const char *sp, int64_t mode, int64_t maxsplit, int64_t right
) {
    PsSeq *seq;
    if (mode == 0 && sn == 0) {
        ps_raise_cstr(PS_VALUE, "empty separator");
    }
    seq = ps_seq_new_k(sizeof(PsBuf), 0, 1);
    if (mode == 0) {
        /* separator mode */
        if (right == 0) {
            int64_t i = 0, left = maxsplit < 0 ? INT64_MAX : maxsplit;
            while (i <= n) {
                int64_t j = i;
                int found = 0;
                if (left == 0) {
                    ps_push_view(seq, p + i, n - i);
                    break;
                }
                while (j + sn <= n) {
                    if (memcmp(p + j, sp, (size_t)sn) == 0) {
                        found = 1;
                        break;
                    }
                    j++;
                }
                if (!found) {
                    ps_push_view(seq, p + i, n - i);
                    break;
                }
                ps_push_view(seq, p + i, j - i);
                left--;
                i = j + sn;
                if (i == n) {
                    ps_push_view(seq, p + n, 0);
                    break;
                }
            }
            return seq;
        }
        /* rsplit: collect match starts right to left. Each match is
           non-overlapping with the one before it, so the next search
           ends where the previous match began. `cuts` ends up in
           descending order, `cuts[0]` the rightmost. */
        {
            int64_t cap = n / (sn > 0 ? sn : 1) + 2;
            int64_t *cuts = malloc((size_t)cap * sizeof(int64_t));
            int64_t count = 0, pos = n;
            if (cuts == NULL) {
                abort();
            }
            while (pos >= sn) {
                int64_t j = pos - sn, found = -1;
                while (j >= 0) {
                    if (memcmp(p + j, sp, (size_t)sn) == 0) {
                        found = j;
                        break;
                    }
                    j--;
                }
                if (found < 0) {
                    break;
                }
                cuts[count++] = found;
                pos = found;
            }
            /* The rightmost min(maxsplit, count) cuts split (all of them
               when maxsplit < 0); in `cuts` they are the first k entries,
               ascending order runs k-1 down to 0. The head ends at the
               smallest used cut and each piece follows one cut. */
            {
                int64_t k = maxsplit < 0 || maxsplit > count ? count : maxsplit;
                int64_t j;
                if (k > 0) {
                    ps_push_view(seq, p, cuts[k - 1]);
                    for (j = k - 1; j >= 0; j--) {
                        int64_t start = cuts[j] + sn;
                        int64_t end = j > 0 ? cuts[j - 1] : n;
                        ps_push_view(seq, p + start, end - start);
                    }
                } else {
                    ps_push_view(seq, p, n);
                }
            }
            free(cuts);
            return seq;
        }
    }
    /* whitespace modes */
    {
        int64_t cap = n / 2 + 2;
        int64_t *lo = malloc((size_t)cap * sizeof(int64_t));
        int64_t *hi = malloc((size_t)cap * sizeof(int64_t));
        int64_t count, w;
        if (lo == NULL || hi == NULL) {
            abort();
        }
        count = ps_scan_words(n, p, lo, hi, mode == 2);
        if (maxsplit < 0 || count <= maxsplit || maxsplit == 0) {
            if (maxsplit == 0 && !right && n > 0) {
                /* str.split(None, 0): only leading whitespace is stripped */
                int64_t s = 0;
                while (s < n) {
                    unsigned char c = (unsigned char)p[s];
                    int space = mode == 2
                                    ? (c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f')
                                    : ps_ws(c);
                    if (!space) {
                        break;
                    }
                    s++;
                }
                ps_push_view(seq, p + s, n - s);
            } else if (maxsplit == 0 && right) {
                /* rsplit(None, 0): only trailing whitespace is stripped */
                int64_t e = n;
                while (e > 0) {
                    unsigned char c = (unsigned char)p[e - 1];
                    int space = mode == 2
                                    ? (c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f')
                                    : ps_ws(c);
                    if (!space) {
                        break;
                    }
                    e--;
                }
                ps_push_view(seq, p, e);
            } else {
                for (w = 0; w < count; w++) {
                    ps_push_view(seq, p + lo[w], hi[w] - lo[w]);
                }
            }
        } else if (!right) {
            /* split: first maxsplit words, then the rest verbatim minus
               surrounding whitespace. */
            int64_t s, e;
            for (w = 0; w < maxsplit; w++) {
                ps_push_view(seq, p + lo[w], hi[w] - lo[w]);
            }
            s = hi[maxsplit - 1];
            e = n;
            while (s < e && ps_ws((unsigned char)p[s])) {
                s++;
            }
            while (e > s && ps_ws((unsigned char)p[e - 1])) {
                e--;
            }
            ps_push_view(seq, p + s, e - s);
        } else {
            /* rsplit: head verbatim minus surrounding ws + last maxsplit words */
            int64_t e = lo[count - maxsplit];
            int64_t s = 0;
            while (e > s && ps_ws((unsigned char)p[e - 1])) {
                e--;
            }
            while (s < e && ps_ws((unsigned char)p[s])) {
                s++;
            }
            ps_push_view(seq, p + s, e - s);
            for (w = count - maxsplit; w < count; w++) {
                ps_push_view(seq, p + lo[w], hi[w] - lo[w]);
            }
        }
        free(lo);
        free(hi);
        return seq;
    }
}

/* splitlines: \n \r \r\n \v \f \x1c-\x1e \x85; keepends flag. */
PsSeq *ps_str_splitlines(int64_t n, const char *p, int64_t keepends) {
    /* The members are fresh copies owned by their cells (ps_push_view moves
       a ps_buf_copy product into the sequence), so the result carries the
       str cell kind: the teardown walk releases each member exactly once. */
    PsSeq *seq = ps_seq_new_k(sizeof(PsBuf), 0, 1);
    int64_t i = 0, start = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        int isbreak = c == '\n' || c == '\r' || c == '\v' || c == '\f' || (c >= 0x1c && c <= 0x1e) || c == 0x85;
        int64_t end;
        if (!isbreak) {
            i++;
            continue;
        }
        end = i;
        if (c == '\r' && i + 1 < n && p[i + 1] == '\n') {
            i += 2;
        } else {
            i++;
        }
        if (keepends) {
            ps_push_view(seq, p + start, i - start);
        } else {
            ps_push_view(seq, p + start, end - start);
        }
        start = i;
    }
    if (start < n) {
        ps_push_view(seq, p + start, n - start);
    }
    return seq;
}

/* The predicate family moved to the code-point walk above (S3). */

void ps_str_zfill(int64_t n, const char *p, int64_t width, PsBuf *out) {
    int64_t pad, s = 0, chars = ps_str_nchars(n, p);
    char *q;
    if (width <= chars) {
        ps_buf_copy(out, p, n);
        return;
    }
    pad = width - chars;
    q = ps_str_backing(n + pad);
    if (n > 0 && (p[0] == '+' || p[0] == '-')) {
        q[0] = p[0];
        s = 1;
    }
    memset(q + s, '0', (size_t)pad);
    memcpy(q + s + pad, p + s, (size_t)(n - s));
    out->len = n + pad;
    out->data = q;
}

/* pad side: 0 = ljust, 1 = rjust, 2 = center. Width counts code points;
   the fill copies byte-wise so a multi-byte fill extends the buffer. */
void ps_str_justify(int64_t n, const char *p, int64_t width, int64_t fn, const char *fc, int64_t side, PsBuf *out) {
    int64_t chars = ps_str_nchars(n, p);
    if (width <= chars) {
        ps_buf_copy(out, p, n);
        return;
    }
    int64_t pad = width - chars;
    int64_t left = side == 0 ? 0 : side == 1 ? pad : pad / 2 + (pad & width & 1);
    if (fn <= 0) {
        fn = 1;
        fc = " ";
    }
    int64_t padb = pad * fn;
    int64_t leftb = left * fn;
    char *q = ps_str_backing(n + padb);
    /* The fill restarts at each side: the left run from the first fill
       byte, the right run again from the first fill byte (CPython does
       not continue the pattern across the text). */
    for (int64_t i = 0; i < leftb; i++) {
        q[i] = fc[i % fn];
    }
    memcpy(q + leftb, p, (size_t)n);
    for (int64_t i = leftb + n; i < n + padb; i++) {
        q[i] = fc[(i - leftb - n) % fn];
    }
    out->len = n + padb;
    out->data = q;
}

void ps_str_removeprefix(int64_t n, const char *p, int64_t sn, const char *sp, PsBuf *out) {
    if (sn <= n && memcmp(p, sp, (size_t)sn) == 0) {
        ps_buf_copy(out, p + sn, n - sn);
        return;
    }
    ps_buf_copy(out, p, n);
}

void ps_str_removesuffix(int64_t n, const char *p, int64_t sn, const char *sp, PsBuf *out) {
    if (sn <= n && sn > 0 && memcmp(p + n - sn, sp, (size_t)sn) == 0) {
        ps_buf_copy(out, p, n - sn);
        return;
    }
    if (sn == 0) {
        ps_buf_copy(out, p, n);
        return;
    }
    ps_buf_copy(out, p, n);
}

/* expandtabs: the tab stops count code points, the bytes copy verbatim. */
void ps_str_expandtabs(int64_t n, const char *p, int64_t tabsize, PsBuf *out) {
    int64_t i = 0, col = 0, total = 0;
    char *q, *w;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        if (c == '\t') {
            int64_t add = tabsize > 0 ? tabsize - col % tabsize : 0;
            total += add;
            col += add;
            i++;
        } else {
            int64_t w2 = ps_utf8_len(c);
            total += w2;
            col += c == '\n' || c == '\r' ? -col : 1;
            i += w2;
        }
    }
    q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    w = q;
    i = 0;
    col = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        if (c == '\t') {
            int64_t add = tabsize > 0 ? tabsize - col % tabsize : 0;
            memset(w, ' ', (size_t)add);
            w += add;
            col += add;
            i++;
        } else {
            int64_t w2 = ps_utf8_len(c);
            memcpy(w, p + i, (size_t)w2);
            w += w2;
            col = c == '\n' || c == '\r' ? 0 : col + 1;
            i += w2;
        }
    }
    out->len = total;
    out->data = q;
}

/* partition: writes three PsBufs into out (16 bytes each, contiguous).
   right = rpartition. Empty sep raises ValueError. */
void ps_str_partition(int64_t n, const char *p, int64_t sn, const char *sp, int64_t right, PsBuf *out_) {
    /* The three bufs are the fields of the synthetic tuple_3 record, whose
       rc word heads the allocation (slice (a) of the step-3 layout
       program): the contiguous buf triple starts one word in. */
    PsBuf *out = (PsBuf *)((char *)out_ + 8);
    int64_t at = -1, i;
    if (sn == 0) {
        ps_raise_cstr(PS_VALUE, "empty separator");
    }
    if (!right) {
        for (i = 0; i + sn <= n; i++) {
            if (memcmp(p + i, sp, (size_t)sn) == 0) {
                at = i;
                break;
            }
        }
    } else {
        for (i = n - sn; i >= 0; i--) {
            if (memcmp(p + i, sp, (size_t)sn) == 0) {
                at = i;
                break;
            }
        }
    }
    if (at < 0) {
        if (!right) {
            ps_buf_copy(&out[0], p, n);
            ps_buf_copy(&out[1], "", 0);
            ps_buf_copy(&out[2], "", 0);
        } else {
            ps_buf_copy(&out[0], "", 0);
            ps_buf_copy(&out[1], "", 0);
            ps_buf_copy(&out[2], p, n);
        }
        return;
    }
    ps_buf_copy(&out[0], p, at);
    ps_buf_copy(&out[1], sp, sn);
    ps_buf_copy(&out[2], p + at + sn, n - at - sn);
}

/* bytes.partition: byte offsets, byte parts (#1424). right = rpartition.
   Empty sep raises ValueError. */
void ps_buf_partition(int64_t n, const char *p, int64_t sn, const char *sp, int64_t right, PsBuf *out_) {
    /* Same rc-first shift as ps_str_partition. */
    PsBuf *out = (PsBuf *)((char *)out_ + 8);
    int64_t at = -1;
    if (sn == 0) {
        ps_raise_cstr(PS_VALUE, "empty separator");
    }
    if (!right) {
        for (int64_t i = 0; i + sn <= n; i++) {
            if (memcmp(p + i, sp, (size_t)sn) == 0) {
                at = i;
                break;
            }
        }
    } else {
        for (int64_t i = n - sn; i >= 0; i--) {
            if (memcmp(p + i, sp, (size_t)sn) == 0) {
                at = i;
                break;
            }
        }
    }
    if (at < 0) {
        if (!right) {
            ps_buf_copy(&out[0], p, n);
            ps_buf_copy(&out[1], "", 0);
            ps_buf_copy(&out[2], "", 0);
        } else {
            ps_buf_copy(&out[0], "", 0);
            ps_buf_copy(&out[1], "", 0);
            ps_buf_copy(&out[2], p, n);
        }
        return;
    }
    ps_buf_copy(&out[0], p, at);
    ps_buf_copy(&out[1], sp, sn);
    ps_buf_copy(&out[2], p + at + sn, n - at - sn);
}

/* bytes.strip family (#1424): the six ASCII whitespace bytes only; str
   additionally strips \x1c-\x1f, U+0085 and U+00A0. which: 0 both,
   1 left, 2 right. */
void ps_buf_strip(int64_t n, const char *p, int64_t which, PsBuf *out) {
    int64_t i = 0;
    int64_t j = n;
    while (which != 2 && i < j && ps_isspace_ascii((unsigned char)p[i])) {
        i++;
    }
    while (which != 1 && j > i && ps_isspace_ascii((unsigned char)p[j - 1])) {
        j--;
    }
    if (i == 0 && j == n) {
        ps_buf_copy(out, p, n);
        return;
    }
    ps_buf_copy(out, p + i, j - i);
}

/* bytes.splitlines (#1424): \n \r \r\n only; str adds \v \f \x1c-\x1e
   and \x85. keepends keeps the break bytes. */
PsSeq *ps_buf_splitlines(int64_t n, const char *p, int64_t keepends) {
    PsSeq *seq = ps_seq_new(sizeof(PsBuf), 0);
    int64_t i = 0, start = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        int isbreak = c == '\n' || c == '\r';
        int64_t end;
        if (!isbreak) {
            i++;
            continue;
        }
        end = i;
        if (c == '\r' && i + 1 < n && p[i + 1] == '\n') {
            i += 2;
        } else {
            i++;
        }
        if (keepends) {
            ps_push_view(seq, p + start, i - start);
        } else {
            ps_push_view(seq, p + start, end - start);
        }
        start = i;
    }
    if (start < n) {
        ps_push_view(seq, p + start, n - start);
    }
    return seq;
}

/* bytes.zfill (#1424): the width counts bytes (str counts code points). */
void ps_buf_zfill(int64_t n, const char *p, int64_t width, PsBuf *out) {
    if (width <= n) {
        ps_buf_copy(out, p, n);
        return;
    }
    int64_t pad = width - n;
    int64_t s = 0;
    char *q = ps_str_backing(n + pad);
    if (n > 0 && (p[0] == '+' || p[0] == '-')) {
        q[0] = p[0];
        s = 1;
    }
    memset(q + s, '0', (size_t)pad);
    memcpy(q + s + pad, p + s, (size_t)(n - s));
    out->len = n + pad;
    out->data = q;
}

/* bytes.ljust / rjust / center (#1424): the width counts bytes. */
void ps_buf_justify(int64_t n, const char *p, int64_t width, int64_t fn, const char *fc, int64_t side, PsBuf *out) {
    if (width <= n) {
        ps_buf_copy(out, p, n);
        return;
    }
    int64_t pad = width - n;
    int64_t left = side == 0 ? 0 : side == 1 ? pad : pad / 2 + (pad & width & 1);
    if (fn <= 0) {
        fn = 1;
        fc = " ";
    }
    int64_t padb = pad * fn;
    int64_t leftb = left * fn;
    char *q = ps_str_backing(n + padb);
    memcpy(q, fc, (size_t)leftb);
    memcpy(q + leftb, p, (size_t)n);
    memset(q + leftb + n, fc[0], (size_t)(padb - leftb));
    out->len = n + padb;
    out->data = q;
}

/* R4/R5: repr of a bytes value (b'...' with escapes) and float(str). */
void ps_repr_bytes(int64_t n, const char *p, PsBuf *out) {
    /* worst case: each byte -> \xNN (4) plus b'' quotes */
    char *q = ps_str_backing(n * 4 + 3);
    char *w = q;
    int64_t i;
    int quote = '\'';
    if (q == NULL) {
        abort();
    }
    for (i = 0; i < n; i++) {
        if (p[i] == '"' && memchr(p, '\'', (size_t)n) == NULL) {
            quote = '"';
        }
    }
    *w++ = 'b';
    *w++ = (char)quote;
    for (i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c == (unsigned char)quote || c == '\\') {
            *w++ = '\\';
            *w++ = (char)c;
        } else if (c == '\n') {
            *w++ = '\\';
            *w++ = 'n';
        } else if (c == '\r') {
            *w++ = '\\';
            *w++ = 'r';
        } else if (c == '\t') {
            *w++ = '\\';
            *w++ = 't';
        } else if (c >= 0x20 && c < 0x7f) {
            *w++ = (char)c;
        } else {
            static const char hex[] = "0123456789abcdef";
            *w++ = '\\';
            *w++ = 'x';
            *w++ = hex[c >> 4];
            *w++ = hex[c & 15];
        }
    }
    *w++ = (char)quote;
    out->len = w - q;
    out->data = q;
}

/* strict float(str): [ws] sign (digits [.digits] [. digits] | inf | nan)
   [e sign digits] [ws]; underscores and trailing junk -> ValueError. */
double ps_float_from_str(int64_t n, const char *p) {
    int64_t i = 0, e = n;
    int sign = 1, any = 0, anyfrac = 0, anyexp = 0;
    double val = 0.0, frac = 0.0, scale = 0.1;
    int64_t exp = 0;
    int expsign = 1;
    while (i < e && ps_ws((unsigned char)p[i])) {
        i++;
    }
    while (e > i && ps_ws((unsigned char)p[e - 1])) {
        e--;
    }
    if (i < e && (p[i] == '+' || p[i] == '-')) {
        if (p[i] == '-') {
            sign = -1;
        }
        i++;
    }
    if (i + 3 <= e && (p[i] == 'i' || p[i] == 'I')) {
        /* inf / infinity */
        if ((p[i + 1] == 'n' || p[i + 1] == 'N') && (p[i + 2] == 'f' || p[i + 2] == 'F')) {
            i += 3;
            if (i + 5 <= e && (p[i] == 'i' || p[i] == 'I')) {
                i += 5;
            }
            if (i != e) {
                ps_raise_code(PS_VALUE);
            }
            return sign > 0 ? 1.0 / 0.0 : -1.0 / 0.0;
        }
    }
    if (i + 3 <= e && (p[i] == 'n' || p[i] == 'N') && (p[i + 1] == 'a' || p[i + 1] == 'A') &&
        (p[i + 2] == 'n' || p[i + 2] == 'N')) {
        i += 3;
        if (i != e) {
            ps_raise_code(PS_VALUE);
        }
        return 0.0 / 0.0;
    }
    while (i < e && ps_isdig((unsigned char)p[i])) {
        val = val * 10.0 + (double)(p[i] - '0');
        i++;
        any = 1;
    }
    if (i < e && p[i] == '.') {
        i++;
        while (i < e && ps_isdig((unsigned char)p[i])) {
            frac += scale * (double)(p[i] - '0');
            scale /= 10.0;
            i++;
            anyfrac = 1;
        }
    }
    if (!any && !anyfrac) {
        ps_raise_code(PS_VALUE);
    }
    val += frac;
    if (i < e && (p[i] == 'e' || p[i] == 'E')) {
        i++;
        if (i < e && (p[i] == '+' || p[i] == '-')) {
            if (p[i] == '-') {
                expsign = -1;
            }
            i++;
        }
        while (i < e && ps_isdig((unsigned char)p[i])) {
            exp = exp * 10 + (p[i] - '0');
            i++;
            anyexp = 1;
        }
        if (!anyexp) {
            ps_raise_code(PS_VALUE);
        }
    }
    if (i != e) {
        ps_raise_code(PS_VALUE);
    }
    if (exp != 0) {
        double mult = 1.0;
        int64_t k;
        for (k = 0; k < exp && k < 400; k++) {
            mult *= 10.0;
        }
        if (expsign < 0) {
            val /= mult;
        } else {
            val *= mult;
        }
    }
    return sign > 0 ? val : -val;
}

/* by-kind list.insert/pop wrappers (generic _c_pieces arg marshaling) */
void ps_seq_insert_i64(PsSeq *s, int64_t i, int64_t v) { ps_seq_insert(s, i, &v); }
void ps_seq_insert_f64(PsSeq *s, int64_t i, double v) { ps_seq_insert(s, i, &v); }
void ps_seq_insert_buf(PsSeq *s, int64_t i, int64_t n, char *p) {
    PsBuf b;
    b.len = n;
    b.data = p;
    ps_rt_str_retain(p);
    ps_seq_insert(s, i, &b);
}

static int64_t ps_pop_index(PsSeq *s, int64_t i) {
    if (i < 0) {
        i += s->len;
    }
    if (i < 0 || i >= s->len) {
        ps_raise_code(PS_INDEX);
    }
    return i;
}

int64_t ps_seq_pop_i64(PsSeq *s, int64_t i) {
    i = ps_pop_index(s, i);
    int64_t v = *(int64_t *)ps_cell(s, i);
    ps_seq_drop(s, i);
    return v;
}

double ps_seq_pop_f64(PsSeq *s, int64_t i) {
    i = ps_pop_index(s, i);
    double v = *(double *)ps_cell(s, i);
    ps_seq_drop(s, i);
    return v;
}

void ps_seq_pop_buf(PsSeq *s, int64_t i, PsBuf *out) {
    i = ps_pop_index(s, i);
    *out = *(PsBuf *)ps_cell(s, i);
    ps_seq_drop(s, i);
}

/* `del xs[i]` drops one slot with the same index wrap and IndexError as pop. */
void ps_seq_del(PsSeq *s, int64_t i) { ps_seq_drop(s, ps_pop_index(s, i)); }

/* Object-member variants count inside the composite: the emission store
   discipline cannot see through a mutation-method call, the same shape as
   ps_seq_insert_buf's str retain. insert gains the container's reference,
   remove ends it, pop transfers it to the caller untouched. */
void ps_seq_insert_obj(PsSeq *s, int64_t i, void *shell) {
    if (shell != NULL) {
        ps_obj_retain(shell);
    }
    ps_seq_insert(s, i, &shell);
}


void *ps_seq_pop_obj(PsSeq *s, int64_t i) {
    i = ps_pop_index(s, i);
    void *v = *(void **)ps_cell(s, i);
    ps_seq_drop(s, i);
    return v;
}

/* The str/bytes twin ends the container-owned reference of the dropped
   element. pop stays a transfer instead: its out cell takes that reference
   to the caller. */
void ps_seq_del_str(PsSeq *s, int64_t i) {
    i = ps_pop_index(s, i);
    char *old = (char *)((PsBuf *)ps_cell(s, i))->data;
    ps_seq_drop(s, i);
    ps_rt_str_release(old);
}

/* The object-member twin ends the container-owned reference of the
   dropped shell. pop stays a transfer for objects too. */
void ps_seq_del_obj(PsSeq *s, int64_t i) {
    i = ps_pop_index(s, i);
    void *old = *(void **)ps_cell(s, i);
    ps_seq_drop(s, i);
    ps_obj_release(old);
}

/* list.clear empties the sequence in place: aliases keep watching the same
   object drain, matching CPython. The scalar element kinds own nothing; the
   str and object kinds end the container's reference of every cell before
   the length drops. */
void ps_seq_clear_i64(PsSeq *s) {
    s->len = 0;
    ps_seq_index_invalidate(s);
}

void ps_seq_clear_f64(PsSeq *s) {
    s->len = 0;
    ps_seq_index_invalidate(s);
}

void ps_seq_clear_buf(PsSeq *s) {
    int64_t i;
    for (i = 0; i < s->len; i++) {
        ps_rt_str_release((char *)((PsBuf *)ps_cell(s, i))->data);
    }
    s->len = 0;
    ps_seq_index_invalidate(s);
}

void ps_seq_clear_obj(PsSeq *s) {
    int64_t i;
    for (i = 0; i < s->len; i++) {
        ps_obj_release(*(void **)ps_cell(s, i));
    }
    s->len = 0;
    ps_seq_index_invalidate(s);
}
