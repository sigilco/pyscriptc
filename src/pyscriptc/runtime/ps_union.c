/* SPDX-License-Identifier: Apache-2.0 */

/* The closed tagged union cell. The compiler assigns the arm tag, so the
   runtime carries no type table at all: construction stores the payload in
   the uniform words, a tag test reads `tag`, and a projection reads the
   payload after lowering has proven the arm. Scalars ride `i` (a float in
   its IEEE bits), str/bytes ride `b`, and rc-first heap objects ride `p`.

   The cell owns the references it stores. String backing and heap objects
   retain on entry, and every projection retains the reference it returns
   because the consuming operation releases evaluation references like any
   other read. */

#include "ps_rt.h"
#include "ps_rc.h"

#include <string.h>

static PsUnion *union_new(int64_t tag) {
    PsUnion *v = ps_alloc((int64_t)sizeof(PsUnion));
    v->rc = ps_rc_new(PS_LAYOUT_UNION);
    v->tag = (int32_t)tag;
    v->shape = 0;
    v->i = 0;
    v->b.len = 0;
    v->b.data = NULL;
    v->p = NULL;
    return v;
}

PsUnion *ps_union_new_none(int64_t tag) { return union_new(tag); }

PsUnion *ps_union_new_bool(int64_t tag, int64_t b) {
    PsUnion *v = union_new(tag);
    v->shape = 3;
    v->i = b ? 1 : 0;
    return v;
}

PsUnion *ps_union_new_int(int64_t tag, int64_t i) {
    PsUnion *v = union_new(tag);
    v->shape = 4;
    v->i = i;
    return v;
}

PsUnion *ps_union_new_float(int64_t tag, double f) {
    PsUnion *v = union_new(tag);
    v->shape = 5;
    memcpy(&v->i, &f, sizeof f);
    return v;
}

static PsUnion *union_new_buf(int64_t tag, int64_t len, char *data) {
    PsUnion *v = union_new(tag);
    ps_rt_str_retain(data);
    v->shape = 1;
    v->b.len = len;
    v->b.data = data;
    return v;
}

PsUnion *ps_union_new_str(int64_t tag, int64_t len, char *data) { return union_new_buf(tag, len, data); }

PsUnion *ps_union_new_bytes(int64_t tag, int64_t len, char *data) { return union_new_buf(tag, len, data); }

PsUnion *ps_union_new_ptr(int64_t tag, void *obj) {
    PsUnion *v = union_new(tag);
    ps_obj_retain(obj);
    v->shape = 2;
    v->p = obj;
    return v;
}

int ps_union_is(const PsUnion *v, int64_t tag) { return v != NULL && v->tag == tag; }

int ps_obj_layout_is(const void *obj, int64_t layout) {
    if (obj == NULL) {
        return 0;
    }
    return ps_rc_layout(*(const uint64_t *)obj) == (unsigned)layout;
}

int ps_union_obj_layout_is(const PsUnion *v, int64_t layout) {
    return v != NULL && v->shape == 2 && ps_obj_layout_is(v->p, layout);
}

int ps_union_scalar_is(const PsUnion *v, int64_t scalar) { return v != NULL && v->shape == scalar; }

int ps_union_bool(const PsUnion *v) { return v->i != 0; }

int64_t ps_union_int(const PsUnion *v) { return v->i; }

double ps_union_float(const PsUnion *v) {
    double f;
    memcpy(&f, &v->i, sizeof f);
    return f;
}

void *ps_union_ptr(const PsUnion *v) {
    ps_obj_retain(v->p);
    return v->p;
}

void ps_union_get_buf(const PsUnion *v, PsBuf *out) {
    ps_rt_str_retain(v->b.data);
    out->len = v->b.len;
    out->data = v->b.data;
}
