/* The try frame machinery - the piece of the exception core that stays in C
   when the rest of the machinery ports to zig (ps_exc.zig). Two reasons:

   1. jmp_buf sizing and alignment are libc-private per platform (glibc's
      __sigsetjmp writes a layout only the libc knows), so the buffer must
      be declared in a TU that sees the real setjmp headers.
   2. Correct codegen across the longjmp boundary needs LLVM's returns_twice
      attribute on the setjmp call, which the C declaration carries and a
      zig extern cannot express. Getting it wrong miscompiles silently on
      exactly the paths exceptions exercise: values live in registers at the
      sigsetjmp must be re-read after the longjmp, and only returns_twice
      forces that.

   Everything else - the tables, the registry, the report and raise paths -
   is layout-independent and lives in zig. The seam is one accessor:
   ps_deliver longjmps through the top frame's buffer without ever sizing
   it. */

#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "ps_compat.h"

typedef struct PsExc PsExc;
extern PsExc *ps_exc_current(void);

typedef struct PsJmp {
    ps_sigjmp_buf buf;
    struct PsJmp *prev;
} PsJmp;

static _Thread_local PsJmp *ps_top;

/* Free list for the jump slots. A `try` runs once per loop iteration in hot
code (a generator's `for` body is a try), so the slot allocation must not be
a malloc/free pair per iteration: the free list reuses the last slot in
amortized constant time. Slots are thread-local and never freed back to the
heap, so a deep nesting peak sets the high-water mark. */
static _Thread_local PsJmp *ps_jmp_free;

typedef int32_t (*ps_try_fn)(void *);

/* The zig delivery path longjmps through the innermost frame's buffer. The
   buffer is opaque outside this file; this accessor is the whole seam. */
void *ps_try_top_buf(void) {
    return ps_top != NULL ? (void *)ps_top->buf : NULL;
}

/* `fn` runs the try body. 0 means the body fell through; 1 means it returned.
The longjmp target is this frame, so `fn` must be called before we return.

The jump buffer is installed with `sigsetjmp(buf, 0)`, not with `setjmp`.
POSIX `setjmp` saves the signal mask on every call, which costs about half a
microsecond; `sigsetjmp` with a savemask of 0 saves no mask and costs a few
nanoseconds. The runtime never blocks or unblocks signals around an unwind, so
the mask save buys nothing and dominated the cost of every `try` body: a
generator loop over ten million items spent five seconds in the mask save
alone. */
__attribute__((noinline)) int32_t ps_try_call(ps_try_fn fn, void *env, int32_t *flow) {
    PsJmp *slot = ps_jmp_free;
    if (slot != NULL) {
        ps_jmp_free = slot->prev;
    } else {
        slot = malloc(sizeof(PsJmp));
        if (slot == NULL) {
            abort();
        }
    }
    slot->prev = ps_top;
    ps_top = slot;
    int code = ps_sigsetjmp(slot->buf, 0);
    if (code != 0) {
        PsJmp *cur = ps_top;
        ps_top = cur->prev;
        cur->prev = ps_jmp_free;
        ps_jmp_free = cur;
        return (int32_t)code;
    }
    int32_t status = fn(env);
    PsJmp *cur = ps_top;
    ps_top = cur->prev;
    cur->prev = ps_jmp_free;
    ps_jmp_free = cur;
    *flow = status;
    return 0;
}

/* Run `fn(env)` and catch the Python-level exception it raises. 0 when the
call returned (its status lands in `*status`), 1 when it raised (`*out` then
holds the record, still the thread's current exception). The event loop uses
this to drive a child coroutine that runs on its own: an exception the child
raises must travel to the awaiting parent, not unwind through the loop's C
frame, where no handler lives and the process would report and exit. The
slot joins the same free list ps_try_call uses, so the cost per poll is the
sigsetjmp alone. */
__attribute__((noinline)) int32_t ps_exc_catch(ps_try_fn fn, void *env, int32_t *status, PsExc **out) {
    PsJmp *slot = ps_jmp_free;
    if (slot != NULL) {
        ps_jmp_free = slot->prev;
    } else {
        slot = malloc(sizeof(PsJmp));
        if (slot == NULL) {
            abort();
        }
    }
    slot->prev = ps_top;
    ps_top = slot;
    int code = ps_sigsetjmp(slot->buf, 0);
    if (code != 0) {
        PsJmp *cur = ps_top;
        ps_top = cur->prev;
        cur->prev = ps_jmp_free;
        ps_jmp_free = cur;
        *out = ps_exc_current();
        return 1;
    }
    *status = fn(env);
    PsJmp *cur = ps_top;
    ps_top = cur->prev;
    cur->prev = ps_jmp_free;
    ps_jmp_free = cur;
    return 0;
}
