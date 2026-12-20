/* The phase-0 threading microbenchmark (#2327): atomic-vs-non-atomic rc
   cost on the dense-copy shape of the #1861 spike (arcbench2.c verbatim
   shape, extended). Long-lived shared objects, dense incref/decref pairs,
   nothing ever freed — isolates the rc-traffic cost the threading decision
   prices. Variants:
     base      no rc traffic (the spike baseline)
     nonatomic plain rc++/rc-- (the spike's 0.3-2.8% measurement)
     seqcst    atomic_fetch_add/sub_explicit(memory_order_seq_cst)
     arcorder  the orderings real ARC implementations use: incref relaxed,
               decref release with an acquire fence only on the zero path
               (Swift/CPython-free-threading shape) */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <stdatomic.h>

typedef struct { long rc; long len; char data[64]; } Obj;
typedef struct { _Atomic long rc; long len; char data[64]; } AObj;

static double now(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

#define NOBJ 1000
#define ITERS 20000
#define COPIES 500
#define REPS 5

static void run_base(Obj **objs, volatile long *sink) {
    double best = 1e9;
    for (int rep = 0; rep < REPS; rep++) {
        double t0 = now();
        long total = 0;
        for (int it = 0; it < ITERS; it++) {
            Obj *refs[8];
            for (int c = 0; c < COPIES; c++) {
                Obj *p = objs[(it * 7 + c) % NOBJ];
                refs[c % 8] = p;
                Obj *q = refs[c % 8];
                refs[c % 8] = NULL;
                total += q->len;
            }
        }
        double t = now() - t0;
        if (t < best) best = t;
        *sink += total;
    }
    printf("base:      %.3f s\n", best);
}

static double run_base_timed(Obj **objs, volatile long *sink) {
    double best = 1e9;
    for (int rep = 0; rep < REPS; rep++) {
        double t0 = now();
        long total = 0;
        for (int it = 0; it < ITERS; it++) {
            Obj *refs[8];
            for (int c = 0; c < COPIES; c++) {
                Obj *p = objs[(it * 7 + c) % NOBJ];
                refs[c % 8] = p;
                Obj *q = refs[c % 8];
                refs[c % 8] = NULL;
                total += q->len;
            }
        }
        double t = now() - t0;
        if (t < best) best = t;
        *sink += total;
    }
    return best;
}

static double run_nonatomic(Obj **objs, volatile long *sink) {
    double best = 1e9;
    for (int rep = 0; rep < REPS; rep++) {
        double t0 = now();
        long total = 0;
        for (int it = 0; it < ITERS; it++) {
            Obj *refs[8];
            for (int c = 0; c < COPIES; c++) {
                Obj *p = objs[(it * 7 + c) % NOBJ];
                p->rc++;
                refs[c % 8] = p;
                Obj *q = refs[c % 8];
                q->rc++;
                refs[c % 8] = NULL;
                p->rc--;
                total += q->len;
                q->rc--;
            }
        }
        double t = now() - t0;
        if (t < best) best = t;
        *sink += total;
    }
    return best;
}

static double run_seqcst(AObj **objs, volatile long *sink) {
    double best = 1e9;
    for (int rep = 0; rep < REPS; rep++) {
        double t0 = now();
        long total = 0;
        for (int it = 0; it < ITERS; it++) {
            AObj *refs[8];
            for (int c = 0; c < COPIES; c++) {
                AObj *p = objs[(it * 7 + c) % NOBJ];
                atomic_fetch_add_explicit(&p->rc, 1, memory_order_seq_cst);
                refs[c % 8] = p;
                AObj *q = refs[c % 8];
                atomic_fetch_add_explicit(&q->rc, 1, memory_order_seq_cst);
                refs[c % 8] = NULL;
                atomic_fetch_sub_explicit(&p->rc, 1, memory_order_seq_cst);
                total += q->len;
                atomic_fetch_sub_explicit(&q->rc, 1, memory_order_seq_cst);
            }
        }
        double t = now() - t0;
        if (t < best) best = t;
        *sink += total;
    }
    return best;
}

static double run_arcorder(AObj **objs, volatile long *sink) {
    double best = 1e9;
    for (int rep = 0; rep < REPS; rep++) {
        double t0 = now();
        long total = 0;
        for (int it = 0; it < ITERS; it++) {
            AObj *refs[8];
            for (int c = 0; c < COPIES; c++) {
                AObj *p = objs[(it * 7 + c) % NOBJ];
                atomic_fetch_add_explicit(&p->rc, 1, memory_order_relaxed);
                refs[c % 8] = p;
                AObj *q = refs[c % 8];
                atomic_fetch_add_explicit(&q->rc, 1, memory_order_relaxed);
                refs[c % 8] = NULL;
                long before = atomic_fetch_sub_explicit(&p->rc, 1, memory_order_release);
                if (before == 1) atomic_thread_fence(memory_order_acquire);
                total += q->len;
                before = atomic_fetch_sub_explicit(&q->rc, 1, memory_order_release);
                if (before == 1) atomic_thread_fence(memory_order_acquire);
            }
        }
        double t = now() - t0;
        if (t < best) best = t;
        *sink += total;
    }
    return best;
}

int main(void) {
    Obj *objs[NOBJ];
    AObj *aobjs[NOBJ];
    for (int i = 0; i < NOBJ; i++) {
        objs[i] = malloc(sizeof(Obj));
        objs[i]->rc = 1; objs[i]->len = i;
        aobjs[i] = malloc(sizeof(AObj));
        atomic_init(&aobjs[i]->rc, 1); aobjs[i]->len = i;
    }
    volatile long sink = 0;

    double t_base = run_base_timed(objs, &sink);
    double t_nonatomic = run_nonatomic(objs, &sink);
    double t_seqcst = run_seqcst(aobjs, &sink);
    double t_arcorder = run_arcorder(aobjs, &sink);

    printf("base:      %.3f s\n", t_base);
    printf("nonatomic: %.3f s (overhead vs base %.1f%%)\n", t_nonatomic, (t_nonatomic / t_base - 1) * 100);
    printf("seqcst:    %.3f s (overhead vs base %.1f%%, vs nonatomic %.1fx)\n",
           t_seqcst, (t_seqcst / t_base - 1) * 100, t_seqcst / t_nonatomic);
    printf("arcorder:  %.3f s (overhead vs base %.1f%%, vs nonatomic %.1fx)\n",
           t_arcorder, (t_arcorder / t_base - 1) * 100, t_arcorder / t_nonatomic);
    printf("sink %ld\n", sink);
    return 0;
}
