/* Isolates pure refcount-traffic cost: objects are LONG-LIVED (no free/reuse
   benefit), but references are copied and dropped constantly — the shape where
   ARC overhead is real: shared objects passing through calls and containers.
   Baseline does the same pointer copies without the rc updates. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct { long rc; long len; char data[64]; } Obj;

static double now(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

#define NOBJ 1000
#define ITERS 20000
#define COPIES 500

int main(void) {
    Obj *objs[NOBJ];
    for (int i = 0; i < NOBJ; i++) {
        objs[i] = malloc(sizeof(Obj));
        objs[i]->rc = 1; objs[i]->len = i;
    }
    volatile long sink = 0;

    /* baseline: copy pointers, no refcounting */
    double t0 = now();
    long total = 0;
    for (int it = 0; it < ITERS; it++) {
        Obj *refs[8];
        for (int c = 0; c < COPIES; c++) {
            Obj *p = objs[(it * 7 + c) % NOBJ];
            /* simulate: store in container, pass to callee, rebind */
            refs[c % 8] = p;
            Obj *q = refs[c % 8];
            refs[c % 8] = NULL;
            total += q->len;
        }
    }
    double t_base = now() - t0;
    sink += total;

    /* ARC: same traffic with incref/decref pairs */
    t0 = now();
    total = 0;
    long live = 0;
    for (int it = 0; it < ITERS; it++) {
        Obj *refs[8];
        for (int c = 0; c < COPIES; c++) {
            Obj *p = objs[(it * 7 + c) % NOBJ];
            p->rc++;                       /* incref on copy out */
            refs[c % 8] = p;
            Obj *q = refs[c % 8];
            q->rc++;                       /* incref on copy to local */
            refs[c % 8] = NULL;
            p->rc--;                       /* decref the dropped container slot */
            total += q->len;
            q->rc--;                       /* decref scope exit */
        }
    }
    double t_arc = now() - t0;
    sink += total;
    for (int i = 0; i < NOBJ; i++) live += objs[i]->rc;

    printf("base: %.3f s\n", t_base);
    printf("arc:  %.3f s (overhead %.1f%%)\n", t_arc, (t_arc/t_base - 1) * 100);
    printf("sink %ld live-rc-sum %ld\n", sink, live);
    return 0;
}
