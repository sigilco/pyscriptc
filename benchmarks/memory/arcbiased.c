/* The biased-refcounting variant (#2327): CPython 3.13+ free-threading's
   answer. Owner-thread rc updates are plain non-atomic ++/--; only the
   sharing path pays the atomic. The fast path costs one predictable
   branch per update. Measured single-threaded (the owner-path dominant
   case: CPython's own measurements put >99% of rc traffic on the owner
   thread in real programs). */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <stdatomic.h>

typedef struct { long rc; long owner; long len; char data[56]; } BObj;
typedef struct { long rc; long len; char data[64]; } Obj;

static double now(void) {
    struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

#define NOBJ 1000
#define ITERS 20000
#define COPIES 500
#define REPS 5
#define ME 42

static double run_base(Obj **objs, volatile long *sink) {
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

static __inline void biased_inc(BObj *o) {
    if (__builtin_expect(o->owner == ME, 1)) o->rc++;
    else atomic_fetch_add_explicit((_Atomic long *)&o->rc, 1, memory_order_relaxed);
}
static __inline void biased_dec(BObj *o) {
    if (__builtin_expect(o->owner == ME, 1)) o->rc--;
    else {
        long before = atomic_fetch_sub_explicit((_Atomic long *)&o->rc, 1, memory_order_release);
        if (before == 1) atomic_thread_fence(memory_order_acquire);
    }
}

static double run_biased(BObj **objs, volatile long *sink) {
    double best = 1e9;
    for (int rep = 0; rep < REPS; rep++) {
        double t0 = now();
        long total = 0;
        for (int it = 0; it < ITERS; it++) {
            BObj *refs[8];
            for (int c = 0; c < COPIES; c++) {
                BObj *p = objs[(it * 7 + c) % NOBJ];
                biased_inc(p);
                refs[c % 8] = p;
                BObj *q = refs[c % 8];
                biased_inc(q);
                refs[c % 8] = NULL;
                biased_dec(p);
                total += q->len;
                biased_dec(q);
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
    BObj *bobjs[NOBJ];
    for (int i = 0; i < NOBJ; i++) {
        objs[i] = malloc(sizeof(Obj));
        objs[i]->rc = 1; objs[i]->len = i;
        bobjs[i] = malloc(sizeof(BObj));
        bobjs[i]->rc = 1; bobjs[i]->owner = ME; bobjs[i]->len = i;
    }
    volatile long sink = 0;

    double t_base = run_base(objs, &sink);
    double t_nonatomic = run_nonatomic(objs, &sink);
    double t_biased = run_biased(bobjs, &sink);

    printf("base:      %.3f s\n", t_base);
    printf("nonatomic: %.3f s (overhead vs base %.1f%%)\n", t_nonatomic, (t_nonatomic / t_base - 1) * 100);
    printf("biased:    %.3f s (overhead vs base %.1f%%, vs nonatomic %.2fx)\n",
           t_biased, (t_biased / t_base - 1) * 100, t_biased / t_nonatomic);
    printf("sink %ld\n", sink);
    return 0;
}
