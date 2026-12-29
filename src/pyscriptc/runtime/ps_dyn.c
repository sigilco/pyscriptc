/* SPDX-License-Identifier: Apache-2.0 */

/* The tagged dynamic value (issue #1226): the sum of the lowered shapes
   (None, bool, int, float, str, list, dict) in one heap cell. The tag names
   the arm and the payload sits at a fixed offset, so a narrowed read is a
   load, not a switch.

   The runtime has no refcounts and no GC (ps_rt.c: the exit registry), so a
   cell lives until the process dies. It is anchored in the same registry as
   every other heap object, so LeakSanitizer stays silent at exit. A cell
   that holds a list or a dict arm points at a PsSeq or a PsMap that the
   runtime already owns, so no ownership propagates through the cell. */

#include "ps_rt.h"
#include "ps_rc.h"

#include <stdlib.h>
#include <string.h>

PsDyn *ps_dyn_new(int32_t tag) {
    PsDyn *v = ps_arena((int64_t)sizeof(PsDyn));
    /* The dynamic cell rewrites its arm through the tag, so the layout id
       stays the generic one until the arms destructor-dispatch in stage
       3; nothing reads the id in stage 1. */
    v->rc = ps_rc_new(PS_LAYOUT_NONE);
    v->tag = tag;
    return v;
}

PsDyn *ps_dyn_new_none(void) { return ps_dyn_new(PS_DYN_NONE); }

PsDyn *ps_dyn_new_bool(int64_t b) {
    PsDyn *v = ps_dyn_new(PS_DYN_BOOL);
    v->i = b ? 1 : 0;
    return v;
}

PsDyn *ps_dyn_new_int(int64_t i) {
    PsDyn *v = ps_dyn_new(PS_DYN_INT);
    v->i = i;
    return v;
}

PsDyn *ps_dyn_new_float(double f) {
    PsDyn *v = ps_dyn_new(PS_DYN_FLOAT);
    memcpy(&v->i, &f, sizeof f);
    return v;
}

PsDyn *ps_dyn_new_str(int64_t len, char *data) {
    PsDyn *v = ps_dyn_new(PS_DYN_STR);
    /* A dynamic cell keeps the string past the call like every other
       owning container. The caller's evaluation reference ends separately
       at the consumption boundary. */
    ps_rt_str_retain(data);
    v->b.len = len;
    v->b.data = data;
    return v;
}

PsDyn *ps_dyn_new_list(void *seq) {
    PsDyn *v = ps_dyn_new(PS_DYN_LIST);
    v->p = seq;
    return v;
}

PsDyn *ps_dyn_new_dict(void *map) {
    PsDyn *v = ps_dyn_new(PS_DYN_DICT);
    v->p = map;
    return v;
}

int ps_dyn_is(const PsDyn *v, int32_t kind) {
    if (v == NULL) {
        return 0;
    }
    if (kind == PS_DYN_INT && v->tag == PS_DYN_BOOL) {
        /* CPython's bool is a subclass of int. */
        return 1;
    }
    return v->tag == kind;
}

int64_t ps_dyn_int(const PsDyn *v) { return v->i; }

double ps_dyn_float(const PsDyn *v) {
    double f;
    memcpy(&f, &v->i, sizeof f);
    return f;
}

int64_t ps_dyn_bool(const PsDyn *v) { return v->i; }

PsBuf ps_dyn_str(const PsDyn *v) { return v->b; }

void *ps_dyn_list(const PsDyn *v) { return v->p; }

void *ps_dyn_dict(const PsDyn *v) { return v->p; }

/* The narrowed read of the str arm (issue #1280): the compiler's `str`
   value is the four-field %ps.str aggregate (byte length, data pointer,
   code-point count, flags), while the cell carries only the 16-byte
   PsBuf prefix. The projection fills the count and the flag from the
   bytes, the same walk `ps_str_counts` does for every other str the
   runtime hands back. */
void ps_dyn_get_str(const PsDyn *v, int64_t *nbytes, char **data, int64_t *nchars, int32_t *flags) {
    if (v == NULL) {
        *nbytes = 0;
        *data = NULL;
        *nchars = 0;
        *flags = 0;
        return;
    }
    *nbytes = v->b.len;
    *data = v->b.data;
    ps_str_counts(v->b.len, v->b.data, nchars, flags);
}

int64_t ps_dyn_len(const PsDyn *v) {
    /* len() of a dynamic value (issue #1661): the count dispatches on the
       arm - the seq length, the map size, the str code-point count - and
       a scalar arm raises the TypeError CPython raises. */
    if (v->tag == PS_DYN_LIST) {
        return ps_seq_len((PsSeq *)v->p);
    }
    if (v->tag == PS_DYN_DICT) {
        return ps_map_len((PsMap *)v->p);
    }
    if (v->tag == PS_DYN_STR) {
        int64_t nbytes = 0, nchars = 0;
        char *data = NULL;
        int32_t flags = 0;
        ps_dyn_get_str(v, &nbytes, &data, &nchars, &flags);
        return nchars;
    }
    ps_raise_cstr(PS_TYPEERROR, "object of type 'int' has no len()");
}

int ps_dyn_truth(const PsDyn *v) {
    if (v == NULL) {
        return 0;
    }
    switch (v->tag) {
    case PS_DYN_NONE:
        return 0;
    case PS_DYN_BOOL:
        return v->i ? 1 : 0;
    case PS_DYN_INT:
        return v->i != 0;
    case PS_DYN_FLOAT: {
        double f = ps_dyn_float(v);
        return f != 0.0 ? 1 : 0;
    }
    case PS_DYN_STR:
        return v->b.len != 0;
    case PS_DYN_LIST:
    case PS_DYN_DICT: {
        PsSeq *s = (PsSeq *)v->p;
        return s != NULL && s->len != 0;
    }
    default:
        return 0;
    }
}

void ps_dyn_store(void *slot, const PsDyn *v) {
    /* A dynamic value crosses a map or a sequence slot as a pointer to its
       cell, so the slot copy is a pointer copy. */
    memcpy(slot, &v, sizeof v);
}

void ps_dyn_load(void *out, const PsDyn *v) { memcpy(out, &v, sizeof v); }

static int dyn_numeric(const PsDyn *v) {
    return v->tag == PS_DYN_BOOL || v->tag == PS_DYN_INT || v->tag == PS_DYN_FLOAT;
}

static double dyn_float_value(const PsDyn *v) {
    if (v->tag == PS_DYN_FLOAT) {
        double f;
        memcpy(&f, &v->i, sizeof f);
        return f;
    }
    return (double)v->i;
}

static int dyn_numeric_eq(const PsDyn *a, const PsDyn *b) {
    if (a->tag != PS_DYN_FLOAT && b->tag != PS_DYN_FLOAT) {
        return a->i == b->i;
    }
    double x = dyn_float_value(a);
    double y = dyn_float_value(b);
    return x == y;
}

static int dyn_eq_cell(const PsDyn *a, const PsDyn *b);

static int dyn_seq_eq(PsSeq *a, PsSeq *b) {
    if (a->len != b->len) {
        return 0;
    }
    for (int64_t i = 0; i < a->len; i++) {
        PsDyn *av = NULL;
        PsDyn *bv = NULL;
        memcpy(&av, (char *)a->data + (size_t)i * (size_t)a->elem, sizeof av);
        memcpy(&bv, (char *)b->data + (size_t)i * (size_t)b->elem, sizeof bv);
        if (!dyn_eq_cell(av, bv)) {
            return 0;
        }
    }
    return 1;
}

static int dyn_map_eq(PsMap *a, PsMap *b) {
    if (a->len != b->len) {
        return 0;
    }
    char *key = malloc((size_t)a->key_size);
    char *avcell = malloc((size_t)a->val_size);
    char *bvcell = malloc((size_t)b->val_size);
    if (key == NULL || avcell == NULL || bvcell == NULL) {
        abort();
    }
    int same = 1;
    for (int64_t i = 0; same && i < a->len; i++) {
        ps_map_key_at(a, i, key);
        if (!ps_map_has(b, key)) {
            same = 0;
            break;
        }
        ps_map_val_at(a, i, avcell);
        ps_map_get(b, key, bvcell);
        PsDyn *av = NULL;
        PsDyn *bv = NULL;
        memcpy(&av, avcell, sizeof av);
        memcpy(&bv, bvcell, sizeof bv);
        same = dyn_eq_cell(av, bv);
    }
    free(key);
    free(avcell);
    free(bvcell);
    return same;
}

static int dyn_eq_cell(const PsDyn *a, const PsDyn *b) {
    if (a == NULL || a->tag == PS_DYN_NONE) {
        return b == NULL || b->tag == PS_DYN_NONE;
    }
    if (b == NULL || b->tag == PS_DYN_NONE) {
        return 0;
    }
    if (dyn_numeric(a) && dyn_numeric(b)) {
        return dyn_numeric_eq(a, b);
    }
    if (a->tag != b->tag) {
        return 0;
    }
    if (a->tag == PS_DYN_STR) {
        return a->b.len == b->b.len && memcmp(a->b.data, b->b.data, (size_t)a->b.len) == 0;
    }
    if (a->tag == PS_DYN_LIST) {
        return dyn_seq_eq((PsSeq *)a->p, (PsSeq *)b->p);
    }
    if (a->tag == PS_DYN_DICT) {
        return dyn_map_eq((PsMap *)a->p, (PsMap *)b->p);
    }
    return a->i == b->i;
}

/* CPython equality over the dynamic sum: numeric arms compare across
   bool/int/float, strings by bytes, and containers recursively. */
int ps_dyn_eq(const PsDyn *a, const PsDyn *b) { return dyn_eq_cell(a, b); }

/* ---- the repr and the str form (issue #1267) --------------------------- */

/* CPython's repr of the sum's arms, recursive over the list and dict arms.
   The str arm rides the shared escape engine (ps_repr_str), the float arm
   the shortest round-trip writer (ps_f64_str), and the list and dict arms
   walk their slots (a list cell is a PsDyn* pointer, a dict value slot is
   a PsDyn* pointer under a PsBuf key).

   The `str_form` walk is the same walk with one difference: print calls
   str(), and str() of a str arm is the text itself where the repr quotes
   it. Every other arm's str form is its repr form. */

static void dyn_repr_cell(PsGrow *g, const PsDyn *v, int str_form);

/* A str arm's repr: the shared escape engine (ps_repr_str) writes the
   quoted form and picks the quote character the way CPython does (single
   quotes unless the text holds one and no double quote). */
static void repr_dyn_str(PsGrow *g, int64_t n, const char *p) {
    PsBuf t;
    ps_repr_str(n, p, &t);
    ps_grow_add(g, t.data, t.len);
    ps_str_release(t.data);
}

static void dyn_repr_seq(PsGrow *g, PsSeq *s, int str_form) {
    ps_grow_byte(g, '[');
    for (int64_t i = 0; i < s->len; i++) {
        if (i > 0) {
            ps_grow_add(g, ", ", 2);
        }
        PsDyn *item = NULL;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        dyn_repr_cell(g, item, str_form);
    }
    ps_grow_byte(g, ']');
}

static void dyn_repr_map(PsGrow *g, PsMap *m, int str_form) {
    char *key = malloc((size_t)m->key_size);
    char *val = malloc((size_t)m->val_size);
    if (key == NULL || val == NULL) {
        abort();
    }
    ps_grow_byte(g, '{');
    for (int64_t i = 0; i < m->len; i++) {
        if (i > 0) {
            ps_grow_add(g, ", ", 2);
        }
        ps_map_key_at(m, i, key);
        PsBuf kb;
        memcpy(&kb, key, sizeof kb);
        repr_dyn_str(g, kb.len, kb.data);
        ps_grow_add(g, ": ", 2);
        ps_map_val_at(m, i, val);
        PsDyn *item = NULL;
        memcpy(&item, val, sizeof item);
        dyn_repr_cell(g, item, str_form);
    }
    ps_grow_byte(g, '}');
    free(key);
    free(val);
}

static void dyn_repr_cell(PsGrow *g, const PsDyn *v, int str_form) {
    if (v == NULL || v->tag == PS_DYN_NONE) {
        ps_grow_add(g, "None", 4);
        return;
    }
    if (v->tag == PS_DYN_BOOL) {
        if (v->i) {
            ps_grow_add(g, "True", 4);
        } else {
            ps_grow_add(g, "False", 5);
        }
        return;
    }
    if (v->tag == PS_DYN_INT) {
        PsBuf t;
        ps_i64_str(v->i, &t);
        ps_grow_add(g, t.data, t.len);
        ps_str_release(t.data);
        return;
    }
    if (v->tag == PS_DYN_FLOAT) {
        double f;
        memcpy(&f, &v->i, sizeof f);
        PsBuf t;
        ps_f64_str(f, &t);
        ps_grow_add(g, t.data, t.len);
        ps_str_release(t.data);
        return;
    }
    if (v->tag == PS_DYN_STR) {
        if (str_form) {
            ps_grow_add(g, v->b.data, v->b.len);
        } else {
            repr_dyn_str(g, v->b.len, v->b.data);
        }
        return;
    }
    if (v->tag == PS_DYN_LIST) {
        /* A container's str form is its repr form, so the nested cells
           keep the quoted str spelling (CPython's `str([...])`). */
        dyn_repr_seq(g, (PsSeq *)v->p, 0);
        return;
    }
    if (v->tag == PS_DYN_DICT) {
        dyn_repr_map(g, (PsMap *)v->p, 0);
        return;
    }
    ps_raise_code(PS_RUNTIME);
}

void ps_dyn_repr(const PsDyn *v, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    dyn_repr_cell(&g, v, 0);
    ps_grow_finish_str(&g, out);
}

/* The `str()` form print lowers to: the str arm's text, every other arm's
   repr. A `dict[str, object]` print rides the same rule: the map itself is
   always its repr, only the nested str arms change. */
void ps_dyn_str_form(const PsDyn *v, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    dyn_repr_cell(&g, v, 1);
    ps_grow_finish_str(&g, out);
}

void ps_dyn_map_repr(const PsMap *m, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    dyn_repr_map(&g, (PsMap *)m, 0);
    ps_grow_finish_str(&g, out);
}

void ps_dyn_seq_repr(const PsSeq *s, PsBuf *out) {
    PsGrow g;
    ps_grow_init(&g);
    dyn_repr_seq(&g, (PsSeq *)s, 0);
    ps_grow_finish_str(&g, out);
}

/* Copy-boxing a concrete container into the sum (issue #1611). A
   `list[int]` stores its elements raw at the concrete stride, where the
   dynamic list arm expects one cell pointer per element; copying is the
   only sound marshalling. The compiler passes the element kind (the
   PS_DYN_* tag) and the concrete stride, both static at the call site.
   Nested concrete containers stay fenced compiler-side, so the element is
   always a scalar or a str here. The str bytes are immutable; the cell
   holds a counted reference through ps_dyn_new_str, and every other arm
   copies by value. */
static PsDyn *dyn_copy_scalar(const char *cell, int64_t kind) {
    switch ((int32_t)kind) {
    case PS_DYN_BOOL:
        return ps_dyn_new_bool((int64_t) * (const signed char *)cell);
    case PS_DYN_INT: {
        int64_t v;
        memcpy(&v, cell, sizeof v);
        return ps_dyn_new_int(v);
    }
    case PS_DYN_FLOAT: {
        double f;
        memcpy(&f, cell, sizeof f);
        return ps_dyn_new_float(f);
    }
    case PS_DYN_STR: {
        int64_t len;
        char *data;
        memcpy(&len, cell, sizeof len);
        memcpy(&data, cell + sizeof len, sizeof data);
        return ps_dyn_new_str(len, data);
    }
    default:
        ps_raise_code(PS_RUNTIME);
        return NULL;
    }
}

void *ps_dyn_copy_seq(void *seqv, int64_t elemkind, int64_t stride) {
    PsSeq *src = (PsSeq *)seqv;
    PsSeq *out = ps_seq_new((int64_t)sizeof(PsDyn *), src->len);
    for (int64_t i = 0; i < src->len; i++) {
        const char *cell = (const char *)src->data + i * stride;
        PsDyn *dyn = dyn_copy_scalar(cell, elemkind);
        ps_seq_set(out, i, &dyn);
    }
    return out;
}

void *ps_dyn_copy_map(void *mapv, int64_t valkind, int64_t val_stride) {
    PsMap *src = (PsMap *)mapv;
    int64_t cap = src->len > 0 ? src->len : 1;
    PsMap *out = ps_map_new(src->key_kind, src->key_size, (int64_t)sizeof(PsDyn *), cap);
    char *key = malloc((size_t)src->key_size);
    char *val = malloc((size_t)val_stride);
    if (key == NULL || val == NULL) {
        abort();
    }
    for (int64_t i = 0; i < src->len; i++) {
        ps_map_key_at(src, i, key);
        ps_map_val_at(src, i, val);
        PsDyn *dyn = dyn_copy_scalar(val, valkind);
        if (src->key_kind == 4 && src->key_size == (int64_t)sizeof(void *)) {
            void *rec = NULL;
            memcpy(&rec, key, sizeof rec);
            if (rec != NULL) {
                ps_obj_retain(rec);
            }
        } else if (src->key_size == (int64_t)sizeof(PsBuf)) {
            ps_rt_str_retain(((PsBuf *)key)->data);
        }
        ps_map_put_owning(out, key, &dyn);
    }
    free(key);
    free(val);
    return out;
}
