/* pyscriptc runtime - the reference-cycle collector (stage 4 of #2337).
 *
 * Bacon-Rajan synchronous trial deletion over the refcounted shell types
 * (list, dict; user classes join when class-instance counting lands). The
 * object model carries everything the algorithm needs already: the rc word
 * leads every shell, the layout id dispatches the trace, and the stage-3
 * cell_kind/val_kind tags are exactly the trace descriptors.
 *
 * Life of a candidate: a release that leaves rc > 0 buffers the object
 * (ps_cyc_buffer, called from the release paths). When the young buffer
 * reaches the adaptive threshold, a pass runs:
 *   markGray   trial-delete: decrement rc once per internal edge;
 *   scan       nodes still rc > 0 are externally referenced - scanBlack
 *              re-blackens their subgraph and restores the trial
 *              decrements; the rest whiten;
 *   gather     the white set is scrubbed from the buffers and freed with
 *              the cyclic teardown, which releases the member memory the
 *              trace never followed (str backing) but never touches shell
 *              member counts - every internal edge was already accounted
 *              in markGray.
 *
 * Correctness leans on the same two invariants as the reference design:
 * every strong reference is counted, and mutators unlink before they
 * release. Collection is confined to non-threaded programs in this stage:
 * the buffering hook tests ps_rc_threaded() and never fires once threads
 * live, so threaded programs keep the pre-collector behavior (cycles
 * leak) - a documented limitation, not a regression.
 *
 * Generations: young and old. A pass walks one generation and skips the
 * older one exactly as it skips immortals; survivors of a young pass
 * promote. Every eighth pass - or an old buffer that outgrows the
 * threshold - is a full pass that walks everything, which is exactly the
 * single-generation algorithm. The skip is sound because trial deletion
 * is conservative in the right direction: an edge from a skipped object
 * is never trial-deleted, so its target reads as externally referenced
 * and survives.
 *
 * The buffer index of a candidate lives in a side table keyed by the
 * object pointer (the rc word has no spare bits: count 0-31, layout
 * 32-61, frozen 62, program 63). Death of a buffered object removes its
 * entry in O(1) - ps_cyc_unbuffer runs at the head of every teardown,
 * before member releases can cascade into a pass that would otherwise
 * walk a half-torn-down object.
 */
#include "ps_rt.h"
#include "ps_rc.h"

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* traced layouts: the shells whose members can reference shells */
static int ps_cyc_traced(uint64_t rc) {
    unsigned layout = ps_rc_layout(rc);
    return layout == PS_LAYOUT_LIST || layout == PS_LAYOUT_DICT;
}

/* ---- the side table ----------------------------------------------------*/

#define PS_CYC_BLACK 0
#define PS_CYC_GRAY 1
#define PS_CYC_WHITE 2

typedef struct {
    void *obj;
    int32_t buf_index; /* slot in its generation's buffer, -1 unbuffered */
    uint8_t color;
    uint8_t gen; /* 0 young, 1 old */
} PsCycEnt;

static PsCycEnt *ps_cyc_tab;
static int64_t ps_cyc_tab_cap; /* power of two */
static int64_t ps_cyc_tab_len;

static void ps_cyc_tab_init(void) {
    if (ps_cyc_tab == NULL) {
        ps_cyc_tab_cap = 1024;
        ps_cyc_tab = calloc((size_t)ps_cyc_tab_cap, sizeof(PsCycEnt));
        if (ps_cyc_tab == NULL) {
            abort();
        }
    }
}

static PsCycEnt *ps_cyc_lookup(void *obj) {
    if (ps_cyc_tab == NULL) {
        return NULL;
    }
    uint64_t h = (uint64_t)obj >> 4;
    h ^= h >> 33;
    h *= 0xff51afd7ed558ccdull;
    h ^= h >> 33;
    int64_t mask = ps_cyc_tab_cap - 1;
    int64_t i = (int64_t)(h & (uint64_t)mask);
    while (ps_cyc_tab[i].obj != NULL) {
        if (ps_cyc_tab[i].obj == obj) {
            return &ps_cyc_tab[i];
        }
        i = (i + 1) & mask;
    }
    return NULL;
}

static void ps_cyc_tab_grow(void);

static PsCycEnt *ps_cyc_ent_for(void *obj) {
    ps_cyc_tab_init();
    if ((ps_cyc_tab_len + 1) * 4 >= ps_cyc_tab_cap * 3) {
        ps_cyc_tab_grow();
    }
    uint64_t h = (uint64_t)obj >> 4;
    h ^= h >> 33;
    h *= 0xff51afd7ed558ccdull;
    h ^= h >> 33;
    int64_t mask = ps_cyc_tab_cap - 1;
    int64_t i = (int64_t)(h & (uint64_t)mask);
    while (ps_cyc_tab[i].obj != NULL) {
        if (ps_cyc_tab[i].obj == obj) {
            return &ps_cyc_tab[i];
        }
        i = (i + 1) & mask;
    }
    ps_cyc_tab[i].obj = obj;
    ps_cyc_tab[i].buf_index = -1;
    ps_cyc_tab[i].color = PS_CYC_BLACK;
    ps_cyc_tab[i].gen = 0;
    ps_cyc_tab_len++;
    return &ps_cyc_tab[i];
}

static void ps_cyc_tab_grow(void) {
    PsCycEnt *old = ps_cyc_tab;
    int64_t oldcap = ps_cyc_tab_cap;
    ps_cyc_tab_cap *= 2;
    ps_cyc_tab = calloc((size_t)ps_cyc_tab_cap, sizeof(PsCycEnt));
    if (ps_cyc_tab == NULL) {
        abort();
    }
    ps_cyc_tab_len = 0;
    for (int64_t i = 0; i < oldcap; i++) {
        if (old[i].obj != NULL) {
            PsCycEnt *e = ps_cyc_ent_for(old[i].obj);
            *e = old[i];
        }
    }
    free(old);
}

/* removal: the object is dead or collected - never dereference it here */
static void ps_cyc_tab_remove(void *obj) {
    if (ps_cyc_tab == NULL) {
        return;
    }
    uint64_t h = (uint64_t)obj >> 4;
    h ^= h >> 33;
    h *= 0xff51afd7ed558ccdull;
    h ^= h >> 33;
    int64_t mask = ps_cyc_tab_cap - 1;
    int64_t i = (int64_t)(h & (uint64_t)mask);
    while (ps_cyc_tab[i].obj != NULL) {
        if (ps_cyc_tab[i].obj == obj) {
            /* backward-shift deletion keeps the probe chains intact */
            int64_t j = i;
            for (;;) {
                ps_cyc_tab[i].obj = NULL;
                for (;;) {
                    j = (j + 1) & mask;
                    if (ps_cyc_tab[j].obj == NULL) {
                        ps_cyc_tab_len--;
                        return;
                    }
                    uint64_t h2 = (uint64_t)ps_cyc_tab[j].obj >> 4;
                    h2 ^= h2 >> 33;
                    h2 *= 0xff51afd7ed558ccdull;
                    h2 ^= h2 >> 33;
                    int64_t home = (int64_t)(h2 & (uint64_t)mask);
                    int64_t d_ij = (j - i) & mask;
                    int64_t d_home = (home - i) & mask;
                    if (d_home == 0 || d_home > d_ij) {
                        ps_cyc_tab[i] = ps_cyc_tab[j];
                        i = j;
                        break;
                    }
                }
            }
        }
        i = (i + 1) & mask;
    }
}

/* ---- the candidate buffers ----------------------------------------------*/

typedef struct {
    void **items;
    int64_t len;
    int64_t cap;
} PsCycBuf;

static PsCycBuf ps_cyc_young;
static PsCycBuf ps_cyc_old;
static int ps_cyc_collecting;
static int64_t ps_cyc_threshold = 512;
static int ps_cyc_since_full;

static void ps_cyc_buf_push(PsCycBuf *b, void *obj) {
    if (b->len == b->cap) {
        b->cap = b->cap ? b->cap * 2 : 256;
        b->items = realloc(b->items, (size_t)b->cap * sizeof(void *));
        if (b->items == NULL) {
            abort();
        }
    }
    b->items[b->len++] = obj;
}

/* swap-removal: the swapped object's table entry tracks its new slot */
static void ps_cyc_buf_drop(PsCycBuf *b, int64_t index) {
    void *top = b->items[--b->len];
    if (index < b->len) {
        b->items[index] = top;
        PsCycEnt *e = ps_cyc_lookup(top);
        if (e != NULL) {
            e->buf_index = (int32_t)index;
        }
    }
}

/* ---- the walk ------------------------------------------------------------*/

typedef struct {
    void **items;
    int64_t len;
    int64_t cap;
} PsCycWork;

static PsCycWork ps_cyc_work;
static PsCycWork ps_cyc_work2;
static PsCycWork ps_cyc_whites;

static void ps_cyc_work_push(PsCycWork *w, void *obj) {
    if (w->len == w->cap) {
        w->cap = w->cap ? w->cap * 2 : 256;
        w->items = realloc(w->items, (size_t)w->cap * sizeof(void *));
        if (w->items == NULL) {
            abort();
        }
    }
    w->items[w->len++] = obj;
}

/* the trace: object members a shell owns. Lists walk object cells
 * (cell_kind 2); dicts walk object vals (val_kind 2). Every other member
 * memory is scalar or str backing - neither can reference a shell. */
static int64_t ps_cyc_trace(void *obj, void **out, int64_t max) {
    uint64_t rc = *(uint64_t *)obj;
    unsigned layout = ps_rc_layout(rc);
    int64_t n = 0;
    if (layout == PS_LAYOUT_LIST) {
        PsSeq *s = (PsSeq *)obj;
        if (s->cell_kind == 2 && s->data != NULL) {
            for (int64_t i = 0; i < s->len && n < max; i++) {
                void *m = ((void **)s->data)[i];
                if (m != NULL && !ps_rc_is_immortal(*(uint64_t *)m) &&
                    ps_cyc_traced(*(uint64_t *)m)) {
                    out[n++] = m;
                }
            }
        }
        return n;
    }
    if (layout == PS_LAYOUT_DICT) {
        PsMap *m = (PsMap *)obj;
        if (m->val_kind == 2 && m->vals != NULL &&
            m->val_size == (int64_t)sizeof(void *)) {
            for (int64_t i = 0; i < m->rows && n < max; i++) {
                if (m->hashes[i] == PS_DEAD_HASH) {
                    continue;
                }
                void *v = *(void **)((char *)m->vals + (size_t)i * (size_t)m->val_size);
                if (v != NULL && !ps_rc_is_immortal(*(uint64_t *)v) &&
                    ps_cyc_traced(*(uint64_t *)v)) {
                    out[n++] = v;
                }
            }
        }
        return n;
    }
    return 0;
}

/* iterative markGray over the worklist; the gen limit skips older objects
 * exactly as it skips immortals */
static void ps_cyc_mark_gray(void *seed, int full) {
    ps_cyc_work.len = 0;
    ps_cyc_work_push(&ps_cyc_work, seed);
    while (ps_cyc_work.len > 0) {
        void *v = ps_cyc_work.items[--ps_cyc_work.len];
        PsCycEnt *e = ps_cyc_ent_for(v);
        if (!full && e->gen == 1) {
            continue;
        }
        if (e->color == PS_CYC_GRAY) {
            continue;
        }
        e->color = PS_CYC_GRAY;
        int64_t cap = 16;
        unsigned lay = ps_rc_layout(*(uint64_t *)v);
        if (lay == PS_LAYOUT_LIST) {
            int64_t l = ((PsSeq *)v)->len;
            if (l > cap) cap = l;
        } else if (lay == PS_LAYOUT_DICT) {
            int64_t r = ((PsMap *)v)->rows;
            if (r > cap) cap = r;
        }
        void **kids = malloc(sizeof(void *) * (size_t)cap);
        if (kids == NULL) {
            abort();
        }
        int64_t n = ps_cyc_trace(v, kids, cap);
        for (int64_t i = 0; i < n; i++) {
            void *w = kids[i];
            if (!ps_rc_is_immortal(*(uint64_t *)w)) {
                *(uint64_t *)w -= 1; /* the trial deletion */
                ps_cyc_work_push(&ps_cyc_work, w);
            }
        }
        free(kids);
    }
}

static void ps_cyc_scan_black(void *seed) {
    /* the second worklist: scan_black runs inside scan's own walk, and one
     * shared vector would eat the outer walk's contents */
    ps_cyc_work2.len = 0;
    ps_cyc_work_push(&ps_cyc_work2, seed);
    while (ps_cyc_work2.len > 0) {
        void *v = ps_cyc_work2.items[--ps_cyc_work2.len];
        PsCycEnt *e = ps_cyc_lookup(v);
        if (e == NULL || e->color != PS_CYC_GRAY) {
            continue;
        }
        e->color = PS_CYC_BLACK;
        int64_t cap = 16;
        unsigned lay = ps_rc_layout(*(uint64_t *)v);
        if (lay == PS_LAYOUT_LIST) {
            int64_t l = ((PsSeq *)v)->len;
            if (l > cap) cap = l;
        } else if (lay == PS_LAYOUT_DICT) {
            int64_t r = ((PsMap *)v)->rows;
            if (r > cap) cap = r;
        }
        void **kids = malloc(sizeof(void *) * (size_t)cap);
        if (kids == NULL) {
            abort();
        }
        int64_t n = ps_cyc_trace(v, kids, cap);
        for (int64_t i = 0; i < n; i++) {
            void *w = kids[i];
            if (!ps_rc_is_immortal(*(uint64_t *)w)) {
                *(uint64_t *)w += 1; /* restore the trial deletion */
                ps_cyc_work_push(&ps_cyc_work, w);
            }
        }
        free(kids);
    }
}

static void ps_cyc_scan(void *seed, int full) {
    ps_cyc_work.len = 0;
    ps_cyc_work_push(&ps_cyc_work, seed);
    while (ps_cyc_work.len > 0) {
        void *v = ps_cyc_work.items[--ps_cyc_work.len];
        PsCycEnt *e = ps_cyc_lookup(v);
        if (e == NULL || e->color != PS_CYC_GRAY) {
            continue;
        }
        if (!full && e->gen == 1) {
            continue;
        }
        if (ps_rc_count(*(uint64_t *)v) > 0) {
            ps_cyc_scan_black(v);
            continue;
        }
        e->color = PS_CYC_WHITE;
        ps_cyc_work_push(&ps_cyc_whites, v);
        int64_t cap = 16;
        unsigned lay = ps_rc_layout(*(uint64_t *)v);
        if (lay == PS_LAYOUT_LIST) {
            int64_t l = ((PsSeq *)v)->len;
            if (l > cap) cap = l;
        } else if (lay == PS_LAYOUT_DICT) {
            int64_t r = ((PsMap *)v)->rows;
            if (r > cap) cap = r;
        }
        void **kids = malloc(sizeof(void *) * (size_t)cap);
        if (kids == NULL) {
            abort();
        }
        int64_t n = ps_cyc_trace(v, kids, cap);
        for (int64_t i = 0; i < n; i++) {
            ps_cyc_work_push(&ps_cyc_work, kids[i]);
        }
        free(kids);
    }
}

/* ---- the cyclic teardown ---------------------------------------------------
 * Frees a white shell's memory WITHOUT touching shell member counts: every
 * internal edge was already accounted in markGray (edges out of black nodes
 * were restored by scanBlack; edges out of white nodes die with their
 * owner). Member memory the trace never followed - str backing in buf
 * cells and keys - releases exactly as the ordinary teardown does. */
static void ps_cyc_free_white(void *obj) {
    unsigned layout = ps_rc_layout(*(uint64_t *)obj);
    if (layout == PS_LAYOUT_LIST) {
        PsSeq *s = (PsSeq *)obj;
        char *base = (char *)s->data;
        if (base != NULL && s->cell_kind == 1 && s->elem == (int64_t)sizeof(PsBuf)) {
            for (int64_t i = 0; i < s->len; i++) {
                PsBuf *cell = (PsBuf *)(base + i * s->elem);
                char *data = (char *)cell->data;
                cell->data = NULL;
                ps_rt_str_release(data);
            }
        }
        free(s->idx_slots);
        free(s->idx_hashes);
        free(s->data);
        ps_disown(s);
        ps_free(s);
        return;
    }
    if (layout == PS_LAYOUT_DICT) {
        PsMap *m = (PsMap *)obj;
        if (m->vals != NULL && m->val_kind == 2 && m->val_size == (int64_t)sizeof(void *)) {
            for (int64_t i = 0; i < m->rows; i++) {
                if (m->hashes[i] == PS_DEAD_HASH) {
                    continue;
                }
                if (m->key_kind != 1 && m->key_kind != 4) {
                    PsBuf *key = (PsBuf *)((char *)m->keys + (size_t)i * (size_t)m->key_size);
                    char *data = (char *)key->data;
                    key->data = NULL;
                    ps_rt_str_release(data);
                }
            }
        }
        free(m->slots);
        free(m->hashes);
        free(m->order);
        free(m->orderpos);
        free(m->keys);
        free(m->vals);
        ps_disown(m);
        ps_free(m);
        return;
    }
}

/* ---- the pass --------------------------------------------------------------*/

static void ps_cyc_pass(int full) {
    PsCycBuf *cand = full ? &ps_cyc_old : &ps_cyc_young;
    ps_cyc_collecting = 1;
    ps_cyc_whites.len = 0;
    int64_t seen = ps_cyc_young.len + (full ? ps_cyc_old.len : 0);

    if (full) {
        /* a full pass walks every candidate of every generation */
        for (int64_t i = 0; i < ps_cyc_young.len; i++) {
            ps_cyc_mark_gray(ps_cyc_young.items[i], 1);
        }
        for (int64_t i = 0; i < ps_cyc_old.len; i++) {
            ps_cyc_mark_gray(ps_cyc_old.items[i], 1);
        }
    } else {
        for (int64_t i = 0; i < cand->len; i++) {
            ps_cyc_mark_gray(cand->items[i], 0);
        }
    }
    if (full) {
        for (int64_t i = 0; i < ps_cyc_young.len; i++) {
            ps_cyc_scan(ps_cyc_young.items[i], 1);
        }
        for (int64_t i = 0; i < ps_cyc_old.len; i++) {
            ps_cyc_scan(ps_cyc_old.items[i], 1);
        }
    } else {
        for (int64_t i = 0; i < cand->len; i++) {
            ps_cyc_scan(cand->items[i], 0);
        }
    }

    /* scrub the white set out of the buffers before any free: the entries
     * are removed while the objects are still alive enough for the table
     * lookup, and the table entries go before the memory does */
    for (int64_t w = 0; w < ps_cyc_whites.len; w++) {
        void *obj = ps_cyc_whites.items[w];
        PsCycEnt *e = ps_cyc_lookup(obj);
        if (e == NULL) {
            continue;
        }
        if (e->buf_index >= 0) {
            PsCycBuf *b = e->gen == 1 ? &ps_cyc_old : &ps_cyc_young;
            ps_cyc_buf_drop(b, e->buf_index);
            e->buf_index = -1;
        }
    }

    /* the young pass's live candidates promote: they survived contact with
     * the collector, so the next young pass never walks them again */
    /* every surviving young candidate promotes - the young buffer empties
     * completely each pass, so no removal scan is needed at all */
    for (int64_t i = 0; i < ps_cyc_young.len; i++) {
        void *obj = ps_cyc_young.items[i];
        PsCycEnt *e = ps_cyc_lookup(obj);
        if (e != NULL) {
            e->gen = 1;
            e->buf_index = (int32_t)ps_cyc_old.len;
            ps_cyc_buf_push(&ps_cyc_old, obj);
        }
    }
    ps_cyc_young.len = 0;

    /* reset colors of everything still tabulated, drop the whites' entries,
     * then free the white memory */
    for (int64_t w = 0; w < ps_cyc_whites.len; w++) {
        ps_cyc_tab_remove(ps_cyc_whites.items[w]);
    }
    for (int64_t i = 0; i < ps_cyc_tab_cap && ps_cyc_tab != NULL; i++) {
        if (ps_cyc_tab[i].obj != NULL && ps_cyc_tab[i].color != PS_CYC_BLACK) {
            ps_cyc_tab[i].color = PS_CYC_BLACK;
        }
    }
    int64_t freed = ps_cyc_whites.len;
    for (int64_t w = 0; w < ps_cyc_whites.len; w++) {
        ps_cyc_free_white(ps_cyc_whites.items[w]);
    }
    ps_cyc_whites.len = 0;

    /* the adaptive threshold: a pass that frees little relative to its
     * candidate count is re-walking live structure - back off by doubling;
     * a productive pass restores */
    if (seen > 0) {
        if (freed * 8 < seen && ps_cyc_threshold < 8192) {
            ps_cyc_threshold *= 2;
        } else if (freed * 2 >= seen && ps_cyc_threshold > 512) {
            ps_cyc_threshold /= 2;
        }
    }
    ps_cyc_collecting = 0;
}

static void ps_cyc_maybe_collect(void) {
    if (ps_cyc_collecting) {
        return;
    }
    if (ps_cyc_young.len >= ps_cyc_threshold) {
        ps_cyc_since_full++;
        if (ps_cyc_since_full >= 8 || ps_cyc_old.len >= ps_cyc_threshold) {
            ps_cyc_pass(1);
            ps_cyc_since_full = 0;
        } else {
            ps_cyc_pass(0);
        }
    }
}

/* ---- the hooks the release paths call ---------------------------------------
 * Buffer: a release left rc > 0, so the object may root a cycle. Death:
 * the object is about to be torn down - its buffer entry must go before
 * member releases can cascade into a pass. Both are no-ops for untraced
 * layouts, immortals, threaded programs and collection-in-progress. */
void ps_cyc_buffer(void *obj) {
    if (obj == NULL || ps_cyc_collecting) {
        return;
    }
    uint64_t rc = *(uint64_t *)obj;
    if (ps_rc_is_immortal(rc) || !ps_cyc_traced(rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        return;
    }
    PsCycEnt *e = ps_cyc_ent_for(obj);
    if (e->buf_index >= 0) {
        return;
    }
    e->buf_index = (int32_t)ps_cyc_young.len;
    e->gen = 0;
    ps_cyc_buf_push(&ps_cyc_young, obj);
    ps_cyc_maybe_collect();
}

void ps_cyc_unbuffer(void *obj) {
    if (obj == NULL || ps_cyc_tab == NULL) {
        return;
    }
    PsCycEnt *e = ps_cyc_lookup(obj);
    if (e == NULL) {
        return;
    }
    if (e->buf_index >= 0) {
        PsCycBuf *b = e->gen == 1 ? &ps_cyc_old : &ps_cyc_young;
        ps_cyc_buf_drop(b, e->buf_index);
    }
    ps_cyc_tab_remove(obj);
}
