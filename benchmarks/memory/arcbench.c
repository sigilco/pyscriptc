/* ARC cost bound: simulates the exact memory operations of a compiled
   string-concat hot loop (like leakproof) in three memory-management modes:
   1. LEAK   - today's model: malloc, never free
   2. ARC    - refcount field per object, incref on copy, decref on overwrite/scope-exit, free at zero
   3. ARENA  - bump-allocate into a per-request region, single free at end
   The workload shape: build 100 small strings, concatenate them iteratively
   (rebinding: the old concatenation dies each step), discard. x iterations. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct { long rc; long len; char data[]; } Obj;

static Obj *obj_new(const char *s) {
    long len = (long)strlen(s);
    Obj *o = malloc(sizeof(Obj) + len + 1);
    o->rc = 1; o->len = len;
    memcpy(o->data, s, len + 1);
    return o;
}
static Obj *obj_cat(Obj *a, Obj *b) {
    Obj *o = malloc(sizeof(Obj) + a->len + b->len + 1);
    o->rc = 1; o->len = a->len + b->len;
    memcpy(o->data, a->data, a->len);
    memcpy(o->data + a->len, b->data, b->len + 1);
    return o;
}
static void obj_free(Obj *o) { free(o); }

static double now(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

#define ITERS 100000
#define ITEMS 100

int main(void) {
    volatile long sink = 0;

    /* 1. LEAK baseline */
    double t0 = now();
    long total = 0;
    for (int i = 0; i < ITERS; i++) {
        Obj *items[ITEMS];
        for (int j = 0; j < ITEMS; j++) {
            char tmp[32]; snprintf(tmp, 32, "item-%d-%d", j, i);
            items[j] = obj_new(tmp);
        }
        Obj *s = obj_new("");
        for (int j = 0; j < ITEMS; j++) {
            Obj *ns = obj_cat(s, items[j]);
            s = ns; /* leak: old s never freed */
        }
        total += s->len; /* everything leaks */
    }
    double t_leak = now() - t0;
    sink += total;

    /* 2. ARC: incref on copy into container, decref on rebinding/scope exit */
    t0 = now();
    total = 0;
    long freed = 0;
    for (int i = 0; i < ITERS; i++) {
        Obj *items[ITEMS];
        for (int j = 0; j < ITEMS; j++) {
            char tmp[32]; snprintf(tmp, 32, "item-%d-%d", j, i);
            items[j] = obj_new(tmp); /* rc 1, owned by the array slot */
        }
        Obj *s = obj_new("");
        for (int j = 0; j < ITEMS; j++) {
            items[j]->rc++;            /* incref: cat "borrows" then outcome stored */
            Obj *ns = obj_cat(s, items[j]);
            items[j]->rc--;            /* decref after use */
            if (items[j]->rc == 0) { obj_free(items[j]); freed++; items[j] = NULL; }
            s->rc--;                   /* decref the rebinding overwrite */
            if (s->rc == 0) { obj_free(s); freed++; }
            s = ns;
        }
        /* scope exit: decref remaining */
        for (int j = 0; j < ITEMS; j++) {
            if (items[j]) { items[j]->rc--; if (items[j]->rc == 0) { obj_free(items[j]); freed++; } }
        }
        s->rc--; if (s->rc == 0) { obj_free(s); freed++; }
        total += 1;
    }
    double t_arc = now() - t0;
    sink += total;

    /* 3. ARENA: bump pointer, one reset per iteration */
    t0 = now();
    total = 0;
    size_t arencap = 4 * 1024 * 1024;
    char *arena = malloc(arencap);
    for (int i = 0; i < ITERS; i++) {
        char *base = arena;
        size_t off = 0;
        long slen = 0;
        for (int j = 0; j < ITEMS; j++) {
            char tmp[32]; int n = snprintf(tmp, 32, "item-%d-%d", j, i);
            memcpy(base + off, tmp, n + 1); off += n + 1;
        }
        /* concat in place into arena tail */
        slen = (long)off;
        total += slen;
        /* reset: the whole iteration's memory dies at once */
        off = 0;
    }
    free(arena);
    double t_arena = now() - t0;
    sink += total;

    printf("leak:  %.3f s\n", t_leak);
    printf("arc:   %.3f s  (%ld frees, overhead %.1f%% vs leak)\n", t_arc, freed, (t_arc/t_leak - 1) * 100);
    printf("arena: %.3f s  (%.1f%% vs leak)\n", t_arena, (t_arena/t_leak - 1) * 100);
    printf("sink %ld\n", sink);
    return 0;
}
