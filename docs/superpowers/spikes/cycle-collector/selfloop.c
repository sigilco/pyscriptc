/* self-loop: xs.append(xs) - a one-node cycle, plus a stress shape */
#include <stdio.h>
#include <stdlib.h>
#include <assert.h>
#include "ps_rt.h"
#include "ps_rc.h"
#define main harness_main_disabled
#include "harness.c"
#undef main
int main(void) {
    /* one-node self cycle */
    PsSeq *a = seq_new(0);
    seq_push_obj(a, a); obj_retain(a);
    obj_release(a); /* drop local: rc 1, self-held garbage */
    collect();
    assert(g_live_shells == 0);
    printf("self loop: reclaimed\n");
    /* stress: 500 interlinked cycles in one pass */
    long before = g_live_shells;
    for (int k = 0; k < 500; k++) {
        PsSeq *x = seq_new(0);
        PsSeq *y = seq_new(0);
        seq_push_obj(x, y); obj_retain(y);
        seq_push_obj(y, x); obj_retain(x);
        obj_release(x);
        obj_release(y);
    }
    assert(g_live_shells - before == 1000);
    collect();
    assert(g_live_shells == before);
    printf("500-cycle stress: all reclaimed in one pass\n");
    printf("SELFLOOP PASS\n");
    return 0;
}
