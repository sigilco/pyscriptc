/* Stage-4 spike (#2331): Bacon-Rajan synchronous trial deletion validated
 * against the real pyscriptc object layouts (ps_rt.h), with the allocation
 * paths mocked (malloc/calloc/free) and everything else real: the rc word
 * contract, the cell_kind/val_kind tags, the member arrays.
 *
 * Validates: a cyclic structure with no external references is fully
 * reclaimed; a cycle member with an external reference survives with its
 * whole subgraph; acyclic garbage reachable from a cycle is reclaimed.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include "ps_rt.h"
#include "ps_rc.h"

/* ---- mocked allocation paths (the real ones are the window allocator) -- */
static void *xalloc(size_t n) {
    void *p = calloc(1, n);
    if (!p) abort();
    return p;
}

static long g_live_shells = 0;

static PsSeq *seq_new(int64_t n) {
    PsSeq *s = xalloc(sizeof(PsSeq));
    s->rc = ps_rc_new(PS_LAYOUT_LIST);
    s->len = n;
    s->elem = sizeof(void *);
    s->cap = n;
    s->cell_kind = 2; /* object shells */
    s->data = n > 0 ? calloc((size_t)n, sizeof(void *)) : NULL;
    g_live_shells++;
    return s;
}

static void seq_push_obj(PsSeq *s, void *obj) {
    if (s->len == s->cap) {
        s->cap = s->cap ? s->cap * 2 : 4;
        s->data = realloc(s->data, (size_t)s->cap * sizeof(void *));
        if (!s->data) abort();
    }
    ((void **)s->data)[s->len++] = obj;
}

/* ---- the counting pair, object shapes only, non-threaded --------------- */
static void obj_retain(void *obj) {
    if (!obj) return;
    uint64_t *w = (uint64_t *)obj;
    if (ps_rc_is_immortal(*w)) return;
    *w += 1;
}

/* forward: the release needs the candidate buffer of the collector */
static void cyc_buffer(void *obj);

static void shell_free(PsSeq *s) {
    free(s->data);
    free(s);
    g_live_shells--;
}

/* ordinary release: decrement; at zero, release members and free */
static void obj_release(void *obj);

static void seq_release_members_and_free(PsSeq *s) {
    if (s->cell_kind == 2) {
        for (int64_t i = 0; i < s->len; i++) {
            void *m = ((void **)s->data)[i];
            ((void **)s->data)[i] = NULL;
            obj_release(m);
        }
    }
    shell_free(s);
}

static void obj_release(void *obj) {
    if (!obj) return;
    uint64_t *w = (uint64_t *)obj;
    if (ps_rc_is_immortal(*w)) return;
    uint32_t count = ps_rc_count(*w);
    assert(count > 0);
    if (count > 1) {
        *w -= 1;
        /* the cycle-collector hook: a release that leaves rc > 0 makes the
         * object a candidate - it may be a cycle root */
        cyc_buffer(obj);
        return;
    }
    *w -= 1;
    seq_release_members_and_free((PsSeq *)obj);
}

/* ---- the collector: synchronous trial deletion, one generation --------- */

/* colors in a side table: the real port wants two spare bits; the rc word
 * has none free today (layout 32-61, frozen 62, program 63) - a design
 * requirement for stage 4 proper. */
#define MAXN 4096
static void *c_keys[MAXN];
static int c_vals[MAXN];
static int c_len = 0;

static int color_of(void *p) {
    for (int i = 0; i < c_len; i++) if (c_keys[i] == p) return c_vals[i];
    return 0;
}
static void color_set(void *p, int c) {
    for (int i = 0; i < c_len; i++) if (c_keys[i] == p) { c_vals[i] = c; return; }
    assert(c_len < MAXN);
    c_keys[c_len] = p; c_vals[c_len] = c; c_len++;
}
enum { BLACK = 0, GRAY = 1, WHITE = 2 };

/* trace: the object members a shell owns - list cell_kind 2 in the spike */
static void trace_children(void *obj, void (*fn)(void *)) {
    PsSeq *s = (PsSeq *)obj;
    if (ps_rc_layout(s->rc) != PS_LAYOUT_LIST) return;
    if (s->cell_kind != 2) return;
    for (int64_t i = 0; i < s->len; i++) {
        void *m = ((void **)s->data)[i];
        if (m) fn(m);
    }
}

static void trial_decref(void *w) { *(uint64_t *)w -= 1; }
static void trial_incref(void *w) { *(uint64_t *)w += 1; }

static void mark_gray(void *v);
static void gray_child(void *w) {
    trial_decref(w);
    mark_gray(w);
}
static void mark_gray(void *v) {
    if (color_of(v) != GRAY) {
        color_set(v, GRAY);
        trace_children(v, gray_child);
    }
}

static void scan_black(void *v);
static void black_child(void *w) {
    trial_incref(w);
    if (color_of(w) != BLACK) scan_black(w);
}
static void scan_black(void *v) {
    color_set(v, BLACK);
    trace_children(v, black_child);
}

static void scan(void *v);
static void scan_child(void *w) { scan(w); }
static void scan(void *v) {
    if (color_of(v) == GRAY) {
        if (ps_rc_count(*(uint64_t *)v) > 0) {
            scan_black(v);
        } else {
            color_set(v, WHITE);
            trace_children(v, scan_child);
        }
    }
}

/* gather: free white shells. Every edge inside the traced subgraph was
 * already accounted in mark_gray (black nodes' edges restored by
 * scan_black), so freeing a white shell releases NOTHING - except member
 * memory the trace never followed (none in the spike: cell_kind 2 members
 * are all shells). */
static int in_white_set(void **set, int n, void *p) {
    for (int i = 0; i < n; i++) if (set[i] == p) return 1;
    return 0;
}

/* candidate buffer */
static void *cand[MAXN];
static int cand_len = 0;
static void cyc_buffer(void *obj) {
    if (ps_rc_layout(*(uint64_t *)obj) != PS_LAYOUT_LIST) return;
    for (int i = 0; i < cand_len; i++) if (cand[i] == obj) return;
    assert(cand_len < MAXN);
    cand[cand_len++] = obj;
}

static long g_passes = 0;
static void collect(void) {
    if (cand_len == 0) return;
    g_passes++;
    for (int i = 0; i < cand_len; i++) mark_gray(cand[i]);
    for (int i = 0; i < cand_len; i++) scan(cand[i]);
    /* gather whites reachable in the whole color table */
    void *white[MAXN];
    int nw = 0;
    for (int i = 0; i < c_len; i++)
        if (c_vals[i] == WHITE) white[nw++] = c_keys[i];
    /* free: members already accounted; just release the shell memory.
     * Subtlety: a white shell's member ARRAY may reference black shells -
     * no release, the edge count was given up in mark_gray. Non-traced
     * member memory (str backing) would release here in the full port. */
    for (int i = 0; i < nw; i++) {
        PsSeq *s = (PsSeq *)white[i];
        shell_free(s);
    }
    cand_len = 0;
    c_len = 0;
}

/* ---- the scenarios ------------------------------------------------------*/

static void test_pure_cycle(void) {
    /* a <-> b, no external refs after the locals drop */
    PsSeq *a = seq_new(0);
    PsSeq *b = seq_new(0);
    seq_push_obj(a, b); obj_retain(b);
    seq_push_obj(b, a); obj_retain(a);
    /* the cycle holds itself: each has rc 2 (local + member) */
    obj_release(a);
    obj_release(b);
    /* locals gone: rc 1 each, pure cyclic garbage */
    collect();
    assert(g_live_shells == 0);
    printf("pure cycle: reclaimed, live=%ld\n", g_live_shells);
}

static void test_externally_held(void) {
    /* a <-> b, but c (live) also points at a: nothing may be freed */
    PsSeq *a = seq_new(0);
    PsSeq *b = seq_new(0);
    PsSeq *c = seq_new(0);
    seq_push_obj(a, b); obj_retain(b);
    seq_push_obj(b, a); obj_retain(a);
    seq_push_obj(c, a); obj_retain(a);
    obj_release(a);
    obj_release(b);
    collect();
    assert(g_live_shells == 3);
    printf("externally held cycle: survives, live=%ld\n", g_live_shells);
    /* now drop c: the whole cycle dies, a and b with it */
    obj_release(c);
    collect();
    assert(g_live_shells == 0);
    printf("after dropping the root: all reclaimed, live=%ld\n", g_live_shells);
}

static void test_cycle_with_dead_tail(void) {
    /* a <-> b cyclic, b -> d acyclic garbage: all three die */
    PsSeq *a = seq_new(0);
    PsSeq *b = seq_new(0);
    PsSeq *d = seq_new(0);
    seq_push_obj(a, b); obj_retain(b);
    seq_push_obj(b, a); obj_retain(a);
    seq_push_obj(b, d); obj_retain(d);
    obj_release(a);
    obj_release(b);
    obj_release(d);
    collect();
    assert(g_live_shells == 0);
    printf("cycle with dead tail: reclaimed, live=%ld\n", g_live_shells);
}

static void test_acyclic_untouched(void) {
    /* plain acyclic ownership: ordinary RC handles it, no collector need */
    PsSeq *a = seq_new(0);
    PsSeq *b = seq_new(0);
    seq_push_obj(a, b); obj_retain(b);
    obj_release(b); /* local gone; b survives inside a */
    obj_release(a); /* a dies, takes b with it - no collection at all */
    assert(g_live_shells == 0);
    printf("acyclic: ordinary rc reclaims, live=%ld, passes=%ld\n", g_live_shells, g_passes);
}

int main(void) {
    test_pure_cycle();
    test_externally_held();
    test_cycle_with_dead_tail();
    test_acyclic_untouched();
    printf("ALL SCENARIOS PASS\n");
    return 0;
}
