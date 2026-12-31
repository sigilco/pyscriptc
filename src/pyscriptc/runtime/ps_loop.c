/* The single-threaded event loop behind `asyncio.run`, sleep, gather and
create_task.

A coroutine frame is a heap object the compiler builds (coro.py). The loop
never names its layout beyond two fixed slots the IR pass guarantees on every
coroutine frame: field 0 is `.ps_state` (i64) and field 1 is `.ps_task`, a
callable cell `{ impl, env }` whose implementation is the frame's env-first
resume shim `coro.<name>.resume.clo(env, frame) -> i32`. Status 0 means the
coroutine is pending, 1 means done — the same numbers the guard transform
uses.

A task is the loop's unit of scheduling. It wraps a frame and outlives a
single step: the task record survives a suspension, so a handle to it stays
valid and `asyncio.create_task` can hand one to the caller. The handle the
program sees is the task pointer itself, so `await task` and `task.result()`
read the same record the loop drives.

`asyncio.sleep(d)` arms a timer row keyed by frame; the loop re-queues the
frame when the deadline passes. `asyncio.gather` registers several frames and
drives them together, so the children interleave exactly like CPython's.

`asyncio.wait_for(aw, d)` runs the awaitable's frame as a task with a
deadline row pointing at the awaiting frame. When the deadline fires first
the loop cancels the task and marks the waiter's row `timed out`; the
awaiter's resume reads the flag and raises `TimeoutError` in the frame
(D2 boundary: the raise happens in the awaiting frame, so it crosses no
live setjmp outside the frame's own try).
*/

#include "ps_rt.h"

#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

/* The mobile archive and the WASI link leave ps_aproc.c out (no fork/exec in
   an app sandbox or a WASI sandbox), so the loop's two hooks into it become
   no-ops there. The macros are clang builtins the target triple sets, so no
   Apple, Android or WASI header is needed: __ANDROID__ covers the NDK
   builds, the two iPhone macros cover the device and the simulator, and
   __wasm__ covers the WASI targets. */
#if defined(__ANDROID__) || defined(__ENVIRONMENT_IPHONE_OS_VERSION_MIN_REQUIRED__) \
    || defined(__ENVIRONMENT_IPHONE_SIMULATOR_VERSION_MIN_REQUIRED__) || defined(__wasm__)
void ps_aproc_pump(void) {}
int32_t ps_aproc_pending(void) { return 0; }
#endif

/* The fd poller (#177): kqueue, epoll or poll() behind one call. This file
   owns the wait; the poller owns the kernel interface. */
#include "ps_poller.h"

/* Offsets into every coroutine frame (coro.py guarantees this layout): the
   rc word heads the record since slice (a) of the step-3 layout program, so
   `.ps_state` sits at 8, `.ps_task` at 16 and `.ps_result` at 24. */
#define PS_STATE_OFF 8
#define PS_TASK_OFF 16

/* --- runtime invariant assertions -----------------------------------------

The forensic layer of #1746. Silent async miscompiles (#1737 the witness)
are semantic invariant violations: every structural verifier passes and the
wrongness only shows in specific interleavings. The assertions here watch
the invariants the loop can observe, so a violation aborts at the
transition that breaks the contract instead of corrupting downstream.

The layer is always compiled in and activates at runtime: set
PS_DEBUG_RT=1 (any value) in the environment and the same binary a user
already has reports violations — no recompile, which is what makes it a
user-space forensic tool and not just a dogfooding one. The cost when
inactive is one branch per frame step.

Invariants watched:
  - a frame's `.ps_task` cell is never null when the loop drives it
    (a null cell otherwise faults with no diagnostic)
  - terminal stickiness: once a frame's `.ps_state` reads DONE (-1), no
    later step of that frame may report pending — a corpse that resumes
    is the zombie class
*/
static int32_t ps_rt_active = -1;

typedef struct {
    void *frame;
} PsRtDone;

#define PS_RT_DONE_CAP 4096
static void *ps_rt_done[PS_RT_DONE_CAP];
static int64_t ps_rt_done_len = 0;

static int32_t ps_rt_on(void) {
    if (ps_rt_active < 0) {
        const char *v = getenv("PS_DEBUG_RT");
        ps_rt_active = (v != NULL && v[0] != '\0' && !(v[0] == '0' && v[1] == '\0')) ? 1 : 0;
    }
    return ps_rt_active;
}

static void ps_rt_violate(const char *what, void *frame) {
    fprintf(stderr, "[ps-rt] INVARIANT VIOLATED: %s (frame=%p)\n", what, frame);
    fprintf(stderr, "[ps-rt] the async runtime broke its own contract; this is a pyscriptc bug — "
                    "please report it with `pyscriptc reduce` output attached\n");
    abort();
}

/* Note the frame's state after a step and check terminal stickiness.
   Returns nothing; a violation aborts. `pending` is what the step just
   reported (1 when the step came back unfinished). */
static void ps_rt_note(void *frame, int32_t pending) {
    if (!ps_rt_on()) {
        return;
    }
    int64_t state = *(int64_t *)((char *)frame + PS_STATE_OFF);
    int32_t was_done = 0;
    for (int64_t i = 0; i < ps_rt_done_len; i++) {
        if (ps_rt_done[i] == frame) {
            was_done = 1;
            break;
        }
    }
    if (was_done && pending) {
        ps_rt_violate("a frame observed at the terminal state resumed as pending (zombie resurrection)", frame);
    }
    if (state == -1 && !was_done) {
        if (ps_rt_done_len < PS_RT_DONE_CAP) {
            ps_rt_done[ps_rt_done_len++] = frame;
        }
    }
}

/* The zombie-class invariant: completion implies the terminal state.
   A poll that reports COMPLETE (1) must mean the frame's state is
   terminal — the async generator's round completion reports ROUND (4)
   instead, so the invariant has no legitimate exception. Reads
   `.ps_state` directly. */
static void ps_rt_complete_means_terminal(void *frame, int32_t status) {
    if (!ps_rt_on() || status != 1) {
        return;
    }
    int64_t state = *(int64_t *)((char *)frame + PS_STATE_OFF);
    if (state != -1) {
        ps_rt_violate("a poll reported COMPLETE but the frame's state is not terminal "
                      "(completion without the terminal write — the #1737 zombie class)", frame);
    }
}

typedef struct PsTask PsTask;

struct PsTask {
    int64_t (*impl)(void *, void *);
    void *env;
    void *frame;
    PsTask *next;
    /* Set once the frame's resume reported completion. */
    int32_t done;
    /* Set once the task ran its coroutine at least once. A task cancelled
       before its first step never runs its body. */
    int32_t ran;
    /* Set while the task sits on the ready queue, so a second push (a repeat
       cancel before the step runs) does not queue it twice. */
    int32_t queued;
    /* Set when the task is cancelled: the loop raises CancelledError into it
       at its next suspension point. */
    int32_t cancelled;
    /* Set when the record backs a task handle (`asyncio.create_task`). A
       handle outlives its awaiter, so its failure waits in the record for
       whoever awaits the task or reads its result. A plain child frame has
       no handle, and its failure waits in the ps_fail table instead. */
    int32_t handle;
    /* The result the task produced, for `task.result()`. The record holds the
       raw value; the caller reads it through the same ABI the frame uses. */
    void *result;
    int64_t result_size;
    /* The exception the task raised, if any. A task that fails does not kill
       the process: the exception waits in the record for whoever awaits it. */
    int32_t exc_code;
    void *exc;
    /* The frames parked on this task, waiting for it to finish. */
    void **waiters;
    int64_t waiter_len;
    int64_t waiter_cap;
    /* A reverse-bridge future linked to this task. Only the loop thread
       writes the task side; completion publishes through the future's own
       mutex so the waiting worker never reads this record. */
    void *future;
    /* The task groups this task belongs to (ps_tg_add links them). The
       failure of a member cancels every sibling at completion — CPython's
       abort scheduling — rather than when the join discovers it. */
    void **groups;
    int64_t group_len;
    int64_t group_cap;
};

/* A wait_for deadline: when it fires before the task completes, the task is
cancelled and the awaiting frame resumes with the timeout outcome. One row
per parked awaiter. */
typedef struct PsDeadline {
    PsTask *task;
    void *awaiter;
    double deadline;
    int64_t seq;
    /* Set when the deadline fired: the awaiter raises TimeoutError. Cleared
       rows are dead (the task finished first). */
    int32_t timed_out;
} PsDeadline;

static PsDeadline *ps_deadlines;
static int64_t ps_deadline_len;
static int64_t ps_deadline_cap;
static int64_t ps_deadline_seq;

typedef struct PsTimer {
    void *frame;
    double deadline;
    int64_t seq;
} PsTimer;

/* A waiter row: `parent` is parked until `child` completes. */
typedef struct PsWait {
    void *child;
    void *parent;
} PsWait;

/* The failure of a child coroutine. A child that raises after a suspension
   is driven by the loop, not by its awaiter, so the exception cannot unwind
   into the awaiter's frame on its own: the loop catches it, parks it here,
   and the awaiter re-raises it at its own await point. The record is keyed
   by the child frame, because that is the handle the awaiter holds. */
typedef struct PsFail {
    void *child;
    PsExc *exc;
} PsFail;

static PsFail *ps_fails;
static int64_t ps_fail_len;
static int64_t ps_fail_cap;
/* The frames with a cancellation pending delivery. ps_task_cancel stores
   the frame here when the task already ran; the next resume reads it back
   through ps_cancel_take at the suspension point and raises CancelledError
   inside the frame — CPython's throw into the coroutine — so the frame's
   own `except CancelledError`/`finally` runs. The delivery is once: the
   read consumes the row. */
static void **ps_cancels;
static int64_t ps_cancel_len;
static int64_t ps_cancel_cap;

/* An fd the loop waits on: a coroutine parks its task on a descriptor and
   the loop wakes it when the descriptor is readable. The rows live between
   drives; a wake drops the row. */
typedef struct PsFdWait {
    int fd;
    PsTask *task;
    /* Set when the poll reported the fd ready: the task re-queues on the
       next drive, before the timers (readiness first, timers after). */
    int32_t ready;
    /* The interest the row watches (POLLIN for the read waits, POLLOUT
       for a connect completing): the unwatch drops exactly it. */
    int32_t events;
} PsFdWait;

static PsFdWait *ps_fd_waits;
static int64_t ps_fd_wait_len;
static int64_t ps_fd_wait_cap;

static PsTask *ps_ready_head;
static PsTask *ps_ready_tail;
static PsTimer *ps_timers;
static int64_t ps_timer_len;
static int64_t ps_timer_cap;
static int64_t ps_timer_seq;
static PsWait ps_waits[64];
static int64_t ps_wait_len;
/* Every task the loop knows about, so `asyncio.run` can wait for the
   outstanding ones and free them at the end. */
static PsTask **ps_tasks;
static int64_t ps_task_len;
static int64_t ps_task_cap;
/* The task the running coroutine belongs to. A coroutine that awaits
   something that is not a plain child frame (a task handle, a lock) needs
   the loop to know which task to park, so the frame records it. */
static void *ps_current_task;
/* The frame `asyncio.run` is driving right now. A failure in it is not
   unhandled the way a detached task's is: the run re-raises it in the
   calling frame after the loop drains, CPython's propagation across the
   run boundary. */
static void *ps_root_frame;
/* Set once the root task has completed and the run has cancelled the rest.
   `asyncio.run` is not done when the event rows happen to be empty: it is
   done when the root has completed and shutdown cancellation has drained. */
static int32_t ps_run_shutdown;
/* The task-table length when run shutdown started. Tasks created by cleanup
   after that point may run while the shutdown drain is active, but CPython
   does not add them to the cancellation gather: they are dropped if still
   pending when the original cleanup tasks finish. */
static int64_t ps_run_shutdown_len;
/* The root completion is not the cancellation itself: CPython first runs
   the ready tasks that were already queued when that completion was
   observed, then the run shutdown begins. `barrier` is the tail of that
   queue segment; tasks appended behind it are outside the pre-shutdown
   drain. */
static int32_t ps_run_shutdown_waiting;
static PsTask *ps_run_shutdown_barrier;

/* The deterministic test clock (PYSC_ASYNC_VIRTUAL_CLOCK=1). The mode is
   deliberately explicit: production runs keep CLOCK_MONOTONIC, while an
   opt-in test run starts at virtual time zero and jumps to the next timer
   only when no ready task remains. External event sources are refused in
   this mode because their completion has no deterministic virtual time. */
static double ps_virtual_now;
static int32_t ps_virtual_active = -1;

static int32_t ps_virtual_clock_on(void) {
    if (ps_virtual_active < 0) {
        const char *v = getenv("PYSC_ASYNC_VIRTUAL_CLOCK");
        ps_virtual_active = (v != NULL && v[0] != '\0' && !(v[0] == '0' && v[1] == '\0')) ? 1 : 0;
    }
    return ps_virtual_active;
}

int32_t ps_loop_test_clock(void) {
    return ps_virtual_clock_on();
}

/* The task that is running right now. The cooperative primitives in
ps_async.c park the running task, so they need to name it. */
void *ps_loop_current_task(void) {
    return ps_current_task;
}

/* The gather operand rows keyed by the awaiting frame (issue #1812);
   the primitives live beside wait_for below. */
typedef struct {
    void *frame;
    void *task;
} PsGather;
static PsGather ps_gathers[256];
static int64_t ps_gather_len = 0;

/* --- the reverse thread bridge -------------------------------------------

`asyncio.get_running_loop()` exposes the one implicit loop as an opaque
record. The record is per run: an object captured in one `asyncio.run` is
closed forever when that run ends, even when a later run starts. Worker
threads never write the loop's ready queue. They append rows to this
mutex-protected FIFO and write the poller's self-pipe; the loop thread is
the only consumer, so the push is the synchronizing edge the memory model
requires. */

typedef void (*ps_bridge_call_fn)(void *env);

typedef struct PsLoopId {
    uint64_t generation;
    int32_t open;
} PsLoopId;

typedef struct PsCFuture {
    pthread_mutex_t lock;
    pthread_cond_t done;
    int32_t state;
    int32_t cancel_requested;
    int64_t result_size;
    int32_t result_retain;
    void *result;
    void *exc;
    void *task;
    void *loop;
    int64_t waiters;
    uint64_t wait_epoch;
} PsCFuture;

enum {
    PS_CFUTURE_PENDING = 0,
    PS_CFUTURE_RESULT = 1,
    PS_CFUTURE_CANCELLED = 2,
    PS_CFUTURE_EXCEPTION = 3
};

enum {
    PS_BRIDGE_CALLBACK = 1,
    PS_BRIDGE_CORO = 2,
    PS_BRIDGE_CANCEL = 3
};

typedef struct PsBridgeRow {
    struct PsBridgeRow *next;
    int32_t kind;
    void *first;
    void *second;
    uint64_t sequence;
} PsBridgeRow;

static pthread_mutex_t ps_bridge_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ps_bridge_processed_cond = PTHREAD_COND_INITIALIZER;
static PsBridgeRow *ps_bridge_head = NULL;
static PsBridgeRow *ps_bridge_tail = NULL;
static int64_t ps_bridge_pending = 0;
static uint64_t ps_bridge_sequence = 0;
static uint64_t ps_bridge_processed = 0;
static int64_t ps_bridge_future_waiters = 0;
static PsLoopId *ps_loop_current = NULL;
static pthread_t ps_loop_owner;
static uint64_t ps_loop_generation = 0;
static int32_t ps_loop_bridge_enabled = 0;

#if !defined(__wasi__) && !defined(__wasm__) && !defined(_WIN32)
#define PS_LOOP_HAS_POLLER 1
#else
#define PS_LOOP_HAS_POLLER 0
#endif

static void ps_loop_open(void) {
    PsLoopId *handle = calloc(1, sizeof(PsLoopId));
    if (handle == NULL) {
        abort();
    }
    handle->open = 1;
    pthread_mutex_lock(&ps_bridge_lock);
    ps_loop_generation++;
    handle->generation = ps_loop_generation;
    ps_loop_current = handle;
    ps_loop_owner = pthread_self();
    pthread_mutex_unlock(&ps_bridge_lock);
    /* Create the wakeup pipe before any user callback can expose this
       handle to a worker. The one-time pipe creation then has a clean
       thread-order edge instead of racing the first reverse push. */
    (void)ps_poller_pipe_fd();
}

static void ps_loop_close(void) {
    pthread_mutex_lock(&ps_bridge_lock);
    if (ps_loop_current != NULL) {
        ps_loop_current->open = 0;
    }
    ps_loop_current = NULL;
    pthread_mutex_unlock(&ps_bridge_lock);
    ps_loop_bridge_enabled = 0;
}

/* `asyncio.get_running_loop()`: the loop object is only valid on the thread
   that runs it. A worker asking for the running loop gets CPython's
   RuntimeError rather than the loop another thread owns. */
void *ps_loop_handle(void) {
    pthread_mutex_lock(&ps_bridge_lock);
    PsLoopId *handle = ps_loop_current;
    pthread_t owner = ps_loop_owner;
    pthread_mutex_unlock(&ps_bridge_lock);
    if (handle == NULL || !pthread_equal(pthread_self(), owner)) {
        ps_raise_cstr(PS_RUNTIME, "no running event loop");
    }
    /* Exposing the handle is what makes a reverse handoff possible, so from
       here the loop waits on the self-pipe instead of assuming that no
       external wakeup can exist. */
    ps_loop_bridge_enabled = 1;
    return handle;
}

/* Append one row. 1 when the row is accepted; 0 when the handle names a
   closed loop. The validation and append are one lock hold: a close can
   race the call, but it cannot split the two. */
static int32_t ps_bridge_push(void *loop, int32_t kind, void *first, void *second) {
    PsBridgeRow *row = calloc(1, sizeof(PsBridgeRow));
    if (row == NULL) {
        abort();
    }
    row->kind = kind;
    row->first = first;
    row->second = second;
    pthread_mutex_lock(&ps_bridge_lock);
    int32_t ok = loop != NULL && loop == ps_loop_current && ((PsLoopId *)loop)->generation == ps_loop_generation
        && ps_loop_current->open;
    int32_t on_owner = pthread_equal(pthread_self(), ps_loop_owner);
    uint64_t sequence = 0;
    if (ok) {
        row->sequence = ++ps_bridge_sequence;
        sequence = row->sequence;
        if (ps_bridge_tail == NULL) {
            ps_bridge_head = ps_bridge_tail = row;
        } else {
            ps_bridge_tail->next = row;
            ps_bridge_tail = row;
        }
        ps_bridge_pending++;
    }
    pthread_mutex_unlock(&ps_bridge_lock);
    if (!ok) {
        free(row);
        return 0;
    }
    ps_poller_wake();
    if (ps_virtual_clock_on() && !on_owner) {
        /* The deterministic bridge is lockstep test infrastructure: a
           producer observes its submission only after the loop thread has
           popped and executed that row. Production keeps the asynchronous
           handoff; only virtual-clock runs wait here. */
        pthread_mutex_lock(&ps_bridge_lock);
        /* The loop frees the row after processing it; the wait compares the
           sequence copied before publication rather than reading the row. */
        while (ps_bridge_processed < sequence) {
            pthread_cond_wait(&ps_bridge_processed_cond, &ps_bridge_lock);
        }
        pthread_mutex_unlock(&ps_bridge_lock);
    }
    return 1;
}

/* Adjust the count of producers blocked on still-pending reverse-bridge
   futures. In the virtual-clock model such a thread cannot inject another
   row until the loop makes progress, so it stops counting as a potential
   producer while it waits. Completion reclassifies it as a producer before
   the wakeup, so the clock cannot jump past the next scripted row. */
static void ps_bridge_future_waiters_add(int64_t delta) {
    if (!ps_virtual_clock_on()) {
        return;
    }
    pthread_mutex_lock(&ps_bridge_lock);
    ps_bridge_future_waiters += delta;
    if (ps_bridge_future_waiters < 0) {
        abort();
    }
    pthread_mutex_unlock(&ps_bridge_lock);
    if (delta > 0) {
        /* The loop may be parked on the self-pipe while a worker is still
           active. The transition into the future wait is what permits the
           next deterministic timer jump. */
        ps_poller_wake();
    }
}

/* A completed future's waiters are producers again even before their threads
   consume the wakeup. Reclassify them at the completion edge itself: this is
   what stops the virtual clock from jumping past the rest of the worker's
   script in the race between the broadcast and the worker's next row. The
   caller already holds the future lock. */
static void ps_cfuture_reclassify_waiters(PsCFuture *future) {
    if (future->waiters > 0) {
        ps_bridge_future_waiters_add(-future->waiters);
        future->waiters = 0;
        future->wait_epoch++;
    }
}

/* True while the injected queue or an awake producer can still add loop work.
   A worker blocked inside a reverse-bridge future wait is not a potential
   producer until the loop completes that future. */
static int32_t ps_bridge_inputs_pending(void) {
    pthread_mutex_lock(&ps_bridge_lock);
    int64_t producers = ps_thread_worker_count() - ps_bridge_future_waiters;
    int32_t pending = ps_bridge_pending != 0 || producers > 0;
    pthread_mutex_unlock(&ps_bridge_lock);
    return pending;
}

int64_t ps_loop_is_closed(void *loop) {
    pthread_mutex_lock(&ps_bridge_lock);
    int64_t closed = loop == NULL || loop != ps_loop_current || ((PsLoopId *)loop)->generation != ps_loop_generation
        || !((PsLoopId *)loop)->open;
    pthread_mutex_unlock(&ps_bridge_lock);
    return closed;
}

void ps_loop_call_threadsafe(void *loop, void *pair) {
    if (!ps_bridge_push(loop, PS_BRIDGE_CALLBACK, pair, NULL)) {
        ps_raise_cstr(PS_RUNTIME, "Event loop is closed");
    }
}

void *ps_cfuture_new(int64_t size, int64_t retain) {
    PsCFuture *future = calloc(1, sizeof(PsCFuture));
    if (future == NULL) {
        abort();
    }
    if (pthread_mutex_init(&future->lock, NULL) != 0 || pthread_cond_init(&future->done, NULL) != 0) {
        abort();
    }
    future->state = PS_CFUTURE_PENDING;
    future->result_size = size;
    future->result_retain = retain != 0;
    future->result = calloc(1, size > 0 ? (size_t)size : 1);
    if (future->result == NULL) {
        abort();
    }
    return future;
}

void ps_loop_submit_coroutine(void *loop, void *frame, void *future_box) {
    PsCFuture *future = (PsCFuture *)future_box;
    pthread_mutex_lock(&future->lock);
    future->loop = loop;
    pthread_mutex_unlock(&future->lock);
    /* The frame crosses from the producer thread to the loop thread. Keep
       one owned reference in the row; the runtime does not yet have a
       release point for completed bridge rows, so this is deliberately a
       retained handoff rather than a borrowed pointer. */
    ps_obj_retain(frame);
    if (!ps_bridge_push(loop, PS_BRIDGE_CORO, frame, future)) {
        ps_raise_cstr(PS_RUNTIME, "Event loop is closed");
    }
}

int64_t ps_cfuture_done(void *future_box) {
    PsCFuture *future = (PsCFuture *)future_box;
    pthread_mutex_lock(&future->lock);
    int64_t done = future->state != PS_CFUTURE_PENDING;
    pthread_mutex_unlock(&future->lock);
    return done;
}

int64_t ps_cfuture_cancelled(void *future_box) {
    PsCFuture *future = (PsCFuture *)future_box;
    pthread_mutex_lock(&future->lock);
    int64_t cancelled = future->state == PS_CFUTURE_CANCELLED;
    pthread_mutex_unlock(&future->lock);
    return cancelled;
}

int64_t ps_cfuture_cancel(void *future_box) {
    PsCFuture *future = (PsCFuture *)future_box;
    pthread_mutex_lock(&future->lock);
    if (future->state != PS_CFUTURE_PENDING || future->cancel_requested) {
        pthread_mutex_unlock(&future->lock);
        return 0;
    }
    /* The concurrent future itself is cancelled immediately: CPython wakes
       its waiters now rather than after the coroutine's cancellation
       cleanup. The loop row below is only propagation into the asyncio task;
       its failure at a closed loop does not undo the future's own outcome. */
    future->cancel_requested = 1;
    future->state = PS_CFUTURE_CANCELLED;
    void *loop = future->loop;
    ps_cfuture_reclassify_waiters(future);
    pthread_cond_broadcast(&future->done);
    pthread_mutex_unlock(&future->lock);
    if (loop == NULL) {
        return 1;
    }
    (void)ps_bridge_push(loop, PS_BRIDGE_CANCEL, NULL, future);
    return 1;
}

/* Block the calling thread until the future completes. Cancellation is an
   outcome every reader reports the same way; the task exception is not
   raised here because `Future.exception()` reads it as a value. */
static int32_t ps_cfuture_wait(void *future_box, double timeout, int32_t timed) {
    PsCFuture *future = (PsCFuture *)future_box;
    struct timespec deadline;
    if (timed && (timeout != timeout || timeout < 0.0)) {
        /* NaN and negative timeouts are already expired in CPython. The
           clamp matters for negative fractions: C truncation otherwise
           leaves a negative nanoseconds field and pthread_cond_timedwait
           returns EINVAL forever. */
        timeout = 0.0;
    }
    if (timed) {
        clock_gettime(CLOCK_REALTIME, &deadline);
        deadline.tv_sec += (time_t)timeout;
        deadline.tv_nsec += (long)((timeout - (double)(time_t)timeout) * 1000000000.0);
        if (deadline.tv_nsec >= 1000000000L) {
            deadline.tv_sec += 1;
            deadline.tv_nsec -= 1000000000L;
        }
    }
    pthread_mutex_lock(&future->lock);
    int32_t waiting_note = 0;
    uint64_t wait_epoch = future->wait_epoch;
    while (future->state == PS_CFUTURE_PENDING) {
        if (!waiting_note) {
            future->waiters++;
            ps_bridge_future_waiters_add(1);
            waiting_note = 1;
            wait_epoch = future->wait_epoch;
        }
        int status = 0;
        if (timed) {
            status = pthread_cond_timedwait(&future->done, &future->lock, &deadline);
        } else {
            status = pthread_cond_wait(&future->done, &future->lock);
        }
        if (timed && status == ETIMEDOUT && future->state == PS_CFUTURE_PENDING) {
            if (waiting_note && future->wait_epoch == wait_epoch) {
                future->waiters--;
                ps_bridge_future_waiters_add(-1);
            }
            pthread_mutex_unlock(&future->lock);
            ps_raise_code(PS_TIMEOUTERROR);
        }
    }
    if (waiting_note && future->wait_epoch == wait_epoch) {
        future->waiters--;
        ps_bridge_future_waiters_add(-1);
    }
    int32_t state = future->state;
    pthread_mutex_unlock(&future->lock);
    if (state == PS_CFUTURE_CANCELLED) {
        /* concurrent.futures.CancelledError is distinct from the asyncio
           cancellation class: the reserved code keeps the two handlers
           apart while printing the same class name. */
        ps_raise_code(PS_CONCURRENT_CANCELLED);
    }
    return state;
}

/* Copy a completed result into the caller's slot. The copy is made under
   the future's lock; the worker never reads the loop task or the coroutine
   frame directly. */
static void ps_cfuture_result_impl(void *future_box, double timeout, int32_t timed, int64_t size, void *out) {
    PsCFuture *future = (PsCFuture *)future_box;
    int32_t state = ps_cfuture_wait(future_box, timeout, timed);
    pthread_mutex_lock(&future->lock);
    void *exc = future->exc;
    if (state == PS_CFUTURE_RESULT && out != NULL && size > 0) {
        int64_t copy = size < future->result_size ? size : future->result_size;
        memcpy(out, future->result, (size_t)copy);
    }
    pthread_mutex_unlock(&future->lock);
    if (state == PS_CFUTURE_EXCEPTION && exc != NULL) {
        ps_raise_exc((PsExc *)exc);
    }
}

void ps_cfuture_result(void *future_box, double timeout, int64_t size, void *out) {
    ps_cfuture_result_impl(future_box, timeout, 1, size, out);
}

void ps_cfuture_result_wait(void *future_box, int64_t size, void *out) {
    ps_cfuture_result_impl(future_box, 0.0, 0, size, out);
}

/* `Future.exception`: wait exactly like `result`, but answer whether the
   completed task carries an exception instead of raising that exception. */
int64_t ps_cfuture_exception_wait(void *future_box, double timeout) {
    return ps_cfuture_wait(future_box, timeout, 1) == PS_CFUTURE_EXCEPTION ? 1 : 0;
}

int64_t ps_cfuture_exception_wait_all(void *future_box) {
    return ps_cfuture_wait(future_box, 0.0, 0) == PS_CFUTURE_EXCEPTION ? 1 : 0;
}

void *ps_cfuture_exception_value(void *future_box) {
    PsCFuture *future = (PsCFuture *)future_box;
    pthread_mutex_lock(&future->lock);
    void *exc = future->state == PS_CFUTURE_EXCEPTION ? future->exc : NULL;
    pthread_mutex_unlock(&future->lock);
    return exc;
}

/* Publish task completion into a bridge future. This runs only on the loop
   thread, from the same completion edge that wakes asyncio waiters. */
static void ps_cfuture_finish(PsTask *task) {
    if (task->future == NULL) {
        return;
    }
    PsCFuture *future = (PsCFuture *)task->future;
    pthread_mutex_lock(&future->lock);
    if (future->state == PS_CFUTURE_PENDING) {
        if (task->cancelled == 2) {
            future->state = PS_CFUTURE_CANCELLED;
        } else if (task->exc != NULL) {
            future->state = PS_CFUTURE_EXCEPTION;
            if (task->exc != NULL) {
                ((PsExc *)task->exc)->flags |= PS_EXC_FLAG_SHARED;
            }
            future->exc = task->exc;
        } else {
            if (future->result_size > 0) {
                memcpy(future->result, (char *)task->frame + 24, (size_t)future->result_size);
                if (future->result_retain) {
                    char *data = *(char **)((char *)future->result + 8);
                    ps_rt_str_retain(data);
                }
            }
            future->state = PS_CFUTURE_RESULT;
        }
        ps_cfuture_reclassify_waiters(future);
        pthread_cond_broadcast(&future->done);
    }
    /* A future cancelled through its own concurrent surface is already
       complete here; the task still finishes independently. Either way the
       future must not keep a pointer into the task record after completion. */
    future->task = NULL;
    pthread_mutex_unlock(&future->lock);
}

static int32_t ps_bridge_callback_shim(void *pair) {
    void **slots = (void **)pair;
    ps_bridge_call_fn impl = (ps_bridge_call_fn)slots[0];
    impl(slots[1]);
    return 0;
}

/* Pop and execute every injected row on the loop thread. Callbacks report
   their exception and the loop keeps running, matching the event-loop
   exception-handler shape; coroutine rows become tasks here, never on the
   producer thread. */
static void ps_bridge_drain(void) {
    for (;;) {
        pthread_mutex_lock(&ps_bridge_lock);
        PsBridgeRow *row = ps_bridge_head;
        if (row != NULL) {
            ps_bridge_head = row->next;
            if (ps_bridge_head == NULL) {
                ps_bridge_tail = NULL;
            }
            ps_bridge_pending--;
        }
        pthread_mutex_unlock(&ps_bridge_lock);
        if (row == NULL) {
            return;
        }
        if (row->kind == PS_BRIDGE_CALLBACK) {
            PsExc *caught = NULL;
            int32_t status = 0;
            if (ps_exc_catch(ps_bridge_callback_shim, row->first, &status, &caught) != 0) {
                ps_report_current("Exception in loop callback:");
                ps_exc_release_current();
            }
        } else if (row->kind == PS_BRIDGE_CORO) {
            PsCFuture *future = (PsCFuture *)row->second;
            PsTask *task = (PsTask *)ps_task_new(row->first);
            task->future = future;
            pthread_mutex_lock(&future->lock);
            future->task = task;
            pthread_mutex_unlock(&future->lock);
            if (ps_run_shutdown) {
                /* A row can win the race against the shutdown snapshot by
                   one lock release. It still belongs to this run's external
                   future surface, so cancel it rather than dropping it when
                   the original cancellation gather finishes. */
                ps_task_cancel(task);
            }
        } else if (row->kind == PS_BRIDGE_CANCEL) {
            PsCFuture *future = (PsCFuture *)row->second;
            pthread_mutex_lock(&future->lock);
            /* The concurrent future has already flipped to CANCELLED. This
               row exists only to propagate the request into the asyncio task
               while that task is still alive. */
            PsTask *task = future->cancel_requested ? (PsTask *)future->task : NULL;
            pthread_mutex_unlock(&future->lock);
            if (task != NULL) {
                ps_task_cancel(task);
            }
        }
        pthread_mutex_lock(&ps_bridge_lock);
        if (row->sequence > ps_bridge_processed) {
            ps_bridge_processed = row->sequence;
        }
        pthread_cond_broadcast(&ps_bridge_processed_cond);
        pthread_mutex_unlock(&ps_bridge_lock);
        free(row);
    }
}

void ps_loop_reset(void) {
    ps_virtual_now = 0.0;
    ps_ready_head = ps_ready_tail = NULL;
    ps_timer_len = 0;
    ps_timer_seq = 0;
    ps_wait_len = 0;
    ps_deadline_len = 0;
    ps_deadline_seq = 0;
    ps_fail_len = 0;
    ps_cancel_len = 0;
    ps_gather_len = 0;
    ps_fd_wait_len = 0;
    ps_run_shutdown = 0;
    ps_run_shutdown_len = -1;
    ps_run_shutdown_waiting = 0;
    ps_run_shutdown_barrier = NULL;
    pthread_mutex_lock(&ps_bridge_lock);
    PsBridgeRow *stale = ps_bridge_head;
    ps_bridge_head = ps_bridge_tail = NULL;
    ps_bridge_pending = 0;
    pthread_mutex_unlock(&ps_bridge_lock);
    while (stale != NULL) {
        PsBridgeRow *next = stale->next;
        /* A reset can only meet rows from a run boundary that already
           rejected new submissions, but completing them here keeps the
           deterministic producer wait total even on that defensive path. */
        pthread_mutex_lock(&ps_bridge_lock);
        if (stale->sequence > ps_bridge_processed) {
            ps_bridge_processed = stale->sequence;
        }
        pthread_cond_broadcast(&ps_bridge_processed_cond);
        pthread_mutex_unlock(&ps_bridge_lock);
        free(stale);
        stale = next;
    }
    ps_loop_bridge_enabled = 0;
    ps_poller_reset();
    for (int64_t i = 0; i < ps_task_len; i++) {
        if (ps_tasks[i]->future != NULL && !ps_tasks[i]->done) {
            /* An unfinished concurrent future can outlive the run. Keeping
               its task shell avoids any dangling task pointer in a late
               cancellation row; completed tasks are safe to reclaim because
               completion clears the future's task pointer. */
            continue;
        }
        free(ps_tasks[i]->waiters);
        free(ps_tasks[i]->result);
        free(ps_tasks[i]->groups);
        free(ps_tasks[i]);
    }
    ps_task_len = 0;
    ps_current_task = NULL;
}

static void ps_ready_push(PsTask *task) {
    if (task->queued) {
        /* A task is on the ready queue once or not at all: a second push
           would link the tail back onto itself and the drain would loop on
           the cycle forever. The gather parks one frame on several tasks,
           and two completions in one drain wake it twice (issue #1812). */
        return;
    }
    task->next = NULL;
    task->queued = 1;
    if (ps_ready_tail == NULL) {
        ps_ready_head = ps_ready_tail = task;
        return;
    }
    ps_ready_tail->next = task;
    ps_ready_tail = task;
}

/* --- fd readiness (the poller's rows) ---------------------------------- */

/* Park the running task on a file descriptor: the loop wakes it when the
   descriptor becomes readable (or the drive times out, whichever comes
   first). The rows are the loop's own; the poller only sees the fds. */
static void ps_loop_wait_fd_events(int fd, int32_t events) {
    if (ps_virtual_clock_on()) {
        ps_raise_cstr(PS_RUNTIME, "the deterministic asyncio test clock does not model file-descriptor waits");
    }
    PsTask *task = ps_current_task;
    if (task == NULL) {
        return;
    }
    for (int64_t i = 0; i < ps_fd_wait_len; i++) {
        if (ps_fd_waits[i].fd == fd) {
            ps_fd_waits[i].task = task;
            return;
        }
    }
    if (ps_fd_wait_len == ps_fd_wait_cap) {
        int64_t cap = ps_fd_wait_cap == 0 ? 8 : ps_fd_wait_cap * 2;
        PsFdWait *grown = realloc(ps_fd_waits, (size_t)cap * sizeof(PsFdWait));
        if (grown == NULL) {
            abort();
        }
        ps_fd_waits = grown;
        ps_fd_wait_cap = cap;
    }
    ps_fd_waits[ps_fd_wait_len].fd = fd;
    ps_fd_waits[ps_fd_wait_len].task = task;
    ps_fd_waits[ps_fd_wait_len].ready = 0;
    ps_fd_waits[ps_fd_wait_len].events = events;
    ps_fd_wait_len++;
    /* The shared poller learns the fd the first time a task parks on it
       (and the selector's registrations add their own interest beside
       this). */
    ps_poller_watch(fd, events);
}

void ps_loop_wait_fd(int fd) { ps_loop_wait_fd_events(fd, 1 /* POLLIN */); }

/* Park the running task until the descriptor is writable: the shape a
   non-blocking connect takes while the handshake completes. */
void ps_loop_wait_fd_write(int fd) { ps_loop_wait_fd_events(fd, 4 /* POLLOUT */); }

/* Drop the task parked on a descriptor (the server close): the row goes
   away, so a loop with no other wait is free to finish. The poller's
   interest is dropped with it. */
void ps_loop_drop_fd_wait(int fd) {
    int64_t out = 0;
    for (int64_t i = 0; i < ps_fd_wait_len; i++) {
        if (ps_fd_waits[i].fd == fd) {
            ps_poller_unwatch(ps_fd_waits[i].fd, ps_fd_waits[i].events);
            continue;
        }
        ps_fd_waits[out++] = ps_fd_waits[i];
    }
    ps_fd_wait_len = out;
}

/* True while a task is parked on an fd: the poller is part of the wait. */
static int32_t ps_fd_waits_pending(void) {
    return ps_fd_wait_len > 0 ? 1 : 0;
}

/* The poll said these fds are ready: mark the rows and re-queue the tasks.
   Readiness wins over timers on the same drive, so a socket that has data
   is read before the next timer fires. */
static void ps_fd_waits_fire(PsPollFd *polls, int count) {
    for (int i = 0; i < count; i++) {
        if (!polls[i].ready) {
            continue;
        }
        for (int64_t j = 0; j < ps_fd_wait_len; j++) {
            if (ps_fd_waits[j].fd == polls[i].fd && ps_fd_waits[j].task != NULL && !ps_fd_waits[j].ready) {
                ps_fd_waits[j].ready = 1;
                PsTask *task = ps_fd_waits[j].task;
                ps_fd_waits[j].task = NULL;
                ps_ready_push(task);
            }
        }
    }
    /* A fired row is done: its task resumes and will re-park with a fresh
       watch if it waits again. The level-triggered poller would report the
       row ready forever (a pipe still holding its byte), so the interest is
       dropped for every row that has no task left. */
    int64_t out = 0;
    for (int64_t j = 0; j < ps_fd_wait_len; j++) {
        if (ps_fd_waits[j].task == NULL) {
            ps_poller_unwatch(ps_fd_waits[j].fd, ps_fd_waits[j].events);
            continue;
        }
        ps_fd_waits[out++] = ps_fd_waits[j];
    }
    ps_fd_wait_len = out;
}

/* Re-queue a task that a primitive woke up. The task is not on the ready
queue yet (the primitive parked it), so the push is unconditional. */
void ps_loop_wake_task(void *task) {
    if (task == NULL) {
        return;
    }
    PsTask *t = (PsTask *)task;
    if (t->queued || t->done) {
        return;
    }
    ps_ready_push(t);
}

/* Read `.ps_task` (field 1) out of a frame: the callable cell holding the
resume shim. The cell is { impl, env }. */
static void ps_task_of(void *frame, int64_t (**impl)(void *, void *), void **env) {
    void *cell = *(void **)((char *)frame + PS_TASK_OFF);
    if (ps_rt_on() && cell == NULL) {
        ps_rt_violate("a frame's .ps_task cell is null at drive time", frame);
    }
    *impl = *(int64_t (**)(void *, void *))cell;
    *env = *(void **)((char *)cell + 8);
}

/* Adapters for ps_exc_catch, which calls a `fn(payload)` shape: the task
   carries its own impl/env, the bare frame reads its cell. */
static int32_t ps_task_shim(void *payload) {
    PsTask *task = payload;
    return (int32_t)task->impl(task->env, task->frame);
}

static int32_t ps_frame_shim(void *payload) {
    int64_t (*impl)(void *, void *);
    void *env;
    ps_task_of(payload, &impl, &env);
    return (int32_t)impl(env, payload);
}

/* Put a frame on the ready queue. The frame keeps its task when it has one
(so the task record survives the step), otherwise the loop makes it a task of
its own. */
static void ps_ready_task(void *frame);

/* Track a task so the loop can wait for it and free it later. */
static void ps_track_task(PsTask *task) {
    if (ps_task_len == ps_task_cap) {
        int64_t cap = ps_task_cap == 0 ? 16 : ps_task_cap * 2;
        PsTask **grown = realloc(ps_tasks, (size_t)cap * sizeof(PsTask *));
        if (grown == NULL) {
            abort();
        }
        ps_tasks = grown;
        ps_task_cap = cap;
    }
    ps_tasks[ps_task_len++] = task;
}

/* The task that wraps a frame, if the loop already knows one. */
static PsTask *ps_task_for_frame(void *frame) {
    for (int64_t i = 0; i < ps_task_len; i++) {
        if (ps_tasks[i]->frame == frame) {
            return ps_tasks[i];
        }
    }
    return NULL;
}

/* Park a frame on a task: the frame resumes when the task completes. */
static void ps_task_add_waiter(PsTask *task, void *frame) {
    for (int64_t i = 0; i < task->waiter_len; i++) {
        if (task->waiters[i] == frame) {
            /* A frame parked on one task twice — the gather re-park is the
               shape — is one wait, not two: the wake re-queues the frame
               once, and a duplicate row would queue it twice. */
            return;
        }
    }
    if (task->waiter_len == task->waiter_cap) {
        int64_t cap = task->waiter_cap == 0 ? 4 : task->waiter_cap * 2;
        void **grown = realloc(task->waiters, (size_t)cap * sizeof(void *));
        if (grown == NULL) {
            abort();
        }
        task->waiters = grown;
        task->waiter_cap = cap;
    }
    task->waiters[task->waiter_len++] = frame;
}

/* Link a task into a task group (ps_tg_add calls this): the membership the
   completion hook cancels siblings through. */
void ps_loop_task_join_group(void *task, void *group) {
    PsTask *t = (PsTask *)task;
    if (t->group_len == t->group_cap) {
        int64_t cap = t->group_cap == 0 ? 2 : t->group_cap * 2;
        void **grown = realloc(t->groups, (size_t)cap * sizeof(void *));
        if (grown == NULL) {
            abort();
        }
        t->groups = grown;
        t->group_cap = cap;
    }
    t->groups[t->group_len++] = group;
}

/* The completion half of the TaskGroup abort contract: a member that fails
   cancels every sibling right away, so a slow sibling never runs past its
   next suspension where the join-ordering discovery would let it finish.
   Cancelling a finished sibling is a no-op, and a sibling that failed first
   keeps its own failure — the join collects it either way. */
static void ps_tg_cancel_siblings(PsTask *failed) {
    for (int64_t g = 0; g < failed->group_len; g++) {
        void *box = failed->groups[g];
        int64_t len = ps_tg_len(box);
        for (int64_t i = 0; i < len; i++) {
            void *member = ps_tg_task(box, i);
            if (member != (void *)failed) {
                ps_task_cancel(member);
            }
        }
    }
}

/* Park a failure the loop caught: the child raised, so its awaiter must see
   the exception at its own await point. One row per child frame. */
static void ps_fail_store(void *child, PsExc *exc);

static void ps_cancel_store(void *frame) {
    for (int64_t i = 0; i < ps_cancel_len; i++) {
        if (ps_cancels[i] == frame) {
            return;
        }
    }
    if (ps_cancel_len == ps_cancel_cap) {
        int64_t cap = ps_cancel_cap == 0 ? 8 : ps_cancel_cap * 2;
        void **grown = realloc(ps_cancels, (size_t)cap * sizeof(void *));
        if (grown == NULL) {
            abort();
        }
        ps_cancels = grown;
        ps_cancel_cap = cap;
    }
    ps_cancels[ps_cancel_len++] = frame;
}

/* The generated suspension continuations call this at re-entry: nonzero
   once when a cancel is pending for the frame, zero otherwise. The read
   consumes the row, so the delivery fires at exactly one resume. */
int64_t ps_cancel_take(void *frame) {
    for (int64_t i = 0; i < ps_cancel_len; i++) {
        if (ps_cancels[i] == frame) {
            ps_cancel_len--;
            for (int64_t j = i; j < ps_cancel_len; j++) {
                ps_cancels[j] = ps_cancels[j + 1];
            }
            return 1;
        }
    }
    return 0;
}

/* Run one ready task once. 1 when the task finished, 0 while pending. A
finished child releases its waiter: the parent re-polls and proceeds.

A task that raises is caught here: the frame runs on the loop's own stack,
with no awaiter below it, so an exception that unwound further would find
no handler and kill the process. The exception is parked against the frame
instead (ps_fail_store), and the frame's awaiter re-raises it at its own
await point.

A failure with no awaiter is unhandled: nothing will ever re-raise it, so
the loop reports it and exits, the way an exception that reaches the top of
the program does. */
static int64_t ps_task_step(PsTask *task) {
    if (task->cancelled && !task->ran) {
        /* Cancelled before the first run: the coroutine never entered, so
           there is no suspension point to throw into — CPython never starts
           the body either. The task stops and the waiters see the
           cancellation. The pending delivery row drops with it: the frame
           never resumes, so nothing would consume it. */
        task->done = 1;
        task->cancelled = 2;
        ps_cancel_take(task->frame);
        for (int64_t i = 0; i < task->waiter_len; i++) {
            ps_ready_task(task->waiters[i]);
        }
        task->waiter_len = 0;
        ps_cfuture_finish(task);
        return 1;
    }
    task->ran = 1;
    PsExc *caught = NULL;
    int32_t status = 0;
    if (ps_exc_catch(ps_task_shim, task, &status, &caught) != 0) {
        status = 2;
    }
    ps_rt_note(task->frame, status == 0 ? 1 : 0);
    ps_rt_complete_means_terminal(task->frame, status);
    if (status == 1 && task->cancelled == 1) {
        /* The coroutine caught the CancelledError and ran to a normal
           return: the task completes with the result, not the cancellation
           (the uncancel-count refinement of 3.11+ stays a documented seam —
           a swallowed cancel reads as a plain completion here). */
        task->cancelled = 0;
    }
    if (status == 1 || status == 2 || status == 4) {
        /* Status 4 (ROUND) is the async generator's round completion: the
           drive is complete exactly like a coroutine's completion — the
           waiters parked on this round wake and read the value — except the
           frame lives on, which is precisely why the zombie invariant
           excludes it. The task wrapper is single-use either way: the next
           round's poll drives the frame directly. */
        task->done = 1;
        int64_t kept = 0;
        int64_t awaiters = 0;
        for (int64_t i = 0; i < ps_wait_len; i++) {
            if (ps_waits[i].child == task->frame) {
                ps_ready_task(ps_waits[i].parent);
                awaiters++;
                continue;
            }
            ps_waits[kept++] = ps_waits[i];
        }
        ps_wait_len = kept;
        /* The frames parked on this task wake up now. */
        for (int64_t i = 0; i < task->waiter_len; i++) {
            ps_ready_task(task->waiters[i]);
        }
        task->waiter_len = 0;
        if (status == 2 && caught != NULL && caught->code == PS_CANCELLED) {
            /* A CancelledError propagating out of the coroutine — thrown in
               by the cancel delivery or raised spontaneously, CPython makes
               no distinction — ends the task cancelled, not failed: the
               exception is not a failure to park, the waiters read the
               cancellation outcome, and the cancellation is not a failure
               the task group aborts on. */
            task->cancelled = 2;
            /* The caught record drops: the catch consumed the pending
               state already, and the waiters raise their own CancelledError
               from the outcome instead of re-raising this one. */
        } else if (status == 2) {
            /* The coroutine failed with a real exception. If it had first
               absorbed a cancellation, the failure is what the task ends
               with — the cancel does not survive the swallow. */
            task->cancelled = 0;
            ps_tg_cancel_siblings(task);
            if (task->handle) {
                /* A task handle keeps its own failure: whoever awaits the
                   task (or reads its result) is the one who sees it, so the
                   exception waits in the record. */
                task->exc = caught;
                task->exc_code = caught != NULL ? caught->code : 0;
            } else if (task->frame == ps_root_frame) {
                /* The root frame's failure is the run's result: park it, and
                   the caller re-raises it where `asyncio.run` returns. */
                ps_fail_store(task->frame, caught);
            } else if (awaiters == 0) {
                /* Nothing awaits this frame, so the exception has no place to
                   go: report it and leave, like an exception that reaches the
                   top of the program. */
                ps_exc_restore(caught);
                ps_report_current(NULL);
                exit(1);
            } else {
                ps_fail_store(task->frame, caught);
            }
        }
        ps_cfuture_finish(task);
    }
    return status;
}

/* `await child` in a coroutine that just found the child pending: park the
parent until the child completes. */
void ps_loop_wait(void *child, void *parent) {
    for (int64_t i = 0; i < ps_wait_len; i++) {
        if (ps_waits[i].parent == parent) {
            ps_waits[i].child = child;
            return;
        }
    }
    if (ps_wait_len < 64) {
        ps_waits[ps_wait_len].child = child;
        ps_waits[ps_wait_len].parent = parent;
        ps_wait_len++;
    }
}

/* Release a coroutine frame whose awaited value was just consumed - slice (e)
   of the step-3 layout program. The compiler emits this only for a child
   frame born inline in the await expression (`await worker(...)`): the frame
   is provably singly referenced there, since nothing in the system retains
   frames and the construction count is the only count the frame ever carries.
   The `.ps_task` closure cell is a raw allocation the object teardown cannot
   see, so it frees here alongside. The zombie-watch entry drops with the
   frame: the memory will recycle, and a new frame at the same address must
   not read as a resurrection of this one. */
void ps_coro_frame_release(void *frame) {
    if (frame == NULL) {
        return;
    }
    for (int64_t i = 0; i < ps_rt_done_len; i++) {
        if (ps_rt_done[i] == frame) {
            ps_rt_done_len--;
            for (int64_t j = i; j < ps_rt_done_len; j++) {
                ps_rt_done[j] = ps_rt_done[j + 1];
            }
            break;
        }
    }
    /* Retire the frame's task wrapper before the memory recycles: the loop
       keys every table on frame pointers, so a stale row would collide with
       whoever reuses the address. The task of a consume-released frame is
       done, handleless and waiterless - it serves no further purpose. The
       wait/timer/fail rows the frame ever had are transient and provably
       gone at completion; the deadline rows key on the task, so they scrub
       with it defensively. */
    for (int64_t i = 0; i < ps_task_len; i++) {
        if (ps_tasks[i]->frame != frame) {
            continue;
        }
        PsTask *task = ps_tasks[i];
        if (task->queued) {
            PsTask **link = &ps_ready_head;
            PsTask *prev = NULL;
            while (*link != NULL) {
                if (*link == task) {
                    *link = task->next;
                    if (ps_ready_tail == task) {
                        ps_ready_tail = prev;
                    }
                    break;
                }
                prev = *link;
                link = &(*link)->next;
            }
        }
        int64_t kept = 0;
        for (int64_t j = 0; j < ps_deadline_len; j++) {
            if (ps_deadlines[j].task != task) {
                ps_deadlines[kept++] = ps_deadlines[j];
            }
        }
        ps_deadline_len = kept;
        free(task->waiters);
        free(task->result);
        free(task->groups);
        free(task);
        ps_tasks[i] = ps_tasks[ps_task_len - 1];
        ps_task_len--;
        break;
    }
    void *cell = *(void **)((char *)frame + PS_TASK_OFF);
    ps_obj_release(frame);
    ps_free(cell);
}

/* --- the child failure channel ------------------------------------------ */

/* Park a failure the loop caught: the child raised, so its awaiter must see
   the exception at its own await point. One row per child frame. */
static void ps_fail_store(void *child, PsExc *exc) {
    for (int64_t i = 0; i < ps_fail_len; i++) {
        if (ps_fails[i].child == child) {
            ps_fails[i].exc = exc;
            return;
        }
    }
    if (ps_fail_len == ps_fail_cap) {
        int64_t cap = ps_fail_cap == 0 ? 8 : ps_fail_cap * 2;
        PsFail *grown = realloc(ps_fails, (size_t)cap * sizeof(PsFail));
        if (grown == NULL) {
            abort();
        }
        ps_fails = grown;
        ps_fail_cap = cap;
    }
    ps_fails[ps_fail_len].child = child;
    ps_fails[ps_fail_len].exc = exc;
    ps_fail_len++;
}

static PsExc *ps_fail_take(void *child) {
    for (int64_t i = 0; i < ps_fail_len; i++) {
        if (ps_fails[i].child == child) {
            PsExc *exc = ps_fails[i].exc;
            ps_fail_len--;
            for (int64_t j = i; j < ps_fail_len; j++) {
                ps_fails[j] = ps_fails[j + 1];
            }
            return exc;
        }
    }
    return NULL;
}

/* `await child` (coro.py's poll): drive the child once and tell the parent
   how it went. 0 pending, 1 done, 2 failed.

   The child's exception is the whole point of status 2. A child that raises
   while the loop drives it has no awaiter on the C stack, so the unwinder
   would walk into the loop's frames, find no handler, and kill the process
   (that was the bug: a `try` around `await` never caught the child's
   failure). Under `ps_exc_catch` the raise lands here instead: the loop
   parks the exception against the child frame and reports status 2. The
   parent then re-raises it at its own await point (ps_await_raise), where
   the parent's own try outline sees it. A child that raises on the parent's
   first poll unwinds into the parent directly and never reaches this. */
int64_t ps_await_poll(void *child, void *parent) {
    (void)parent;
    /* A failure parked by an earlier step: the parent is re-polling the same
       child, so report the failure again without driving the frame. */
    for (int64_t i = 0; i < ps_fail_len; i++) {
        if (ps_fails[i].child == child) {
            return 2;
        }
    }
    PsExc *caught = NULL;
    int32_t status = 0;
    if (ps_exc_catch(ps_frame_shim, child, &status, &caught) != 0) {
        ps_fail_store(child, caught);
        return 2;
    }
    ps_rt_note(child, status == 0 ? 1 : 0);
    ps_rt_complete_means_terminal(child, status);
    return status;
}

/* Re-raise the child's failure in the caller (the awaiting parent). The
   parent runs this inside its own resume body, so its try outline sees the
   exception exactly where CPython's awaiter would. */
void ps_await_raise(void *child) {
    PsExc *exc = ps_fail_take(child);
    if (exc != NULL) {
        ps_raise_exc(exc);
    }
}


static double ps_now(void) {
    if (ps_virtual_clock_on()) {
        return ps_virtual_now;
    }
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void ps_arm(void *frame, double delay) {
    if (ps_timer_len == ps_timer_cap) {
        int64_t cap = ps_timer_cap == 0 ? 8 : ps_timer_cap * 2;
        PsTimer *grown = realloc(ps_timers, (size_t)cap * sizeof(PsTimer));
        if (grown == NULL) {
            abort();
        }
        ps_timers = grown;
        ps_timer_cap = cap;
    }
    ps_timers[ps_timer_len].frame = frame;
    ps_timers[ps_timer_len].deadline = ps_now() + delay;
    ps_timers[ps_timer_len].seq = ps_timer_seq++;
    ps_timer_len++;
}

/* --- wait_for deadlines -------------------------------------------------- */

/* Record a wait_for deadline: `task` runs under a deadline, and when the
deadline fires first the loop cancels the task and marks the row so the
awaiter's resume raises TimeoutError. */
static void ps_deadline_arm(PsTask *task, void *awaiter, double delay) {
    if (ps_deadline_len == ps_deadline_cap) {
        int64_t cap = ps_deadline_cap == 0 ? 8 : ps_deadline_cap * 2;
        PsDeadline *grown = realloc(ps_deadlines, (size_t)cap * sizeof(PsDeadline));
        if (grown == NULL) {
            abort();
        }
        ps_deadlines = grown;
        ps_deadline_cap = cap;
    }
    ps_deadlines[ps_deadline_len].task = task;
    ps_deadlines[ps_deadline_len].awaiter = awaiter;
    ps_deadlines[ps_deadline_len].deadline = ps_now() + delay;
    ps_deadlines[ps_deadline_len].seq = ps_deadline_seq++;
    ps_deadlines[ps_deadline_len].timed_out = 0;
    ps_deadline_len++;
}

/* Drop every deadline row parked on `awaiter` (the await finished, one way
or the other). */
static void ps_deadline_drop(void *awaiter) {
    int64_t kept = 0;
    for (int64_t i = 0; i < ps_deadline_len; i++) {
        if (ps_deadlines[i].awaiter == awaiter) {
            continue;
        }
        ps_deadlines[kept++] = ps_deadlines[i];
    }
    ps_deadline_len = kept;
}

/* The wait_for outcome an awaiter reads after its resume: 0 not timed out,
1 the deadline fired (the awaiter raises TimeoutError). */
static int32_t ps_deadline_fired(void *awaiter) {
    for (int64_t i = 0; i < ps_deadline_len; i++) {
        if (ps_deadlines[i].awaiter == awaiter && ps_deadlines[i].timed_out) {
            return 1;
        }
    }
    return 0;
}

/* Fire every expired wait_for deadline: cancel the task (a suspended task
stops at its next resume) and re-queue the awaiter, which reads the flag and
raises TimeoutError. Earliest first, ties by arm order, like the timer heap. */
static void ps_fire_deadlines(void) {
    double now = ps_now();
    for (;;) {
        int64_t best = -1;
        for (int64_t i = 0; i < ps_deadline_len; i++) {
            if (ps_deadlines[i].timed_out || ps_deadlines[i].deadline > now) {
                continue;
            }
            if (best == -1 || ps_deadlines[i].deadline < ps_deadlines[best].deadline ||
                (ps_deadlines[i].deadline == ps_deadlines[best].deadline && ps_deadlines[i].seq < ps_deadlines[best].seq)) {
                best = i;
            }
        }
        if (best == -1) {
            return;
        }
        PsDeadline *row = &ps_deadlines[best];
        row->timed_out = 1;
        /* The cancel wakes the awaiter: a task that never ran is finished at
           once (its waiters wake now), and a task that already ran stops at
           its next step (the cancel re-queues it, and that step wakes the
           waiters). The deadline row never queues the awaiter itself: doing
           both would run the awaiter twice. */
        ps_task_cancel(row->task);
        now = ps_now();
    }
}

static int32_t ps_deadlines_pending(void) {
    return ps_deadline_len > 0 ? 1 : 0;
}

/* --- asyncio.timeout (issue #1813) -------------------------------------- */

/* The object is the boxed deadline parameter: relative for `timeout`,
   absolute for `timeout_at`, armed at the context entry (CPython arms in
   `__aenter__`, never at construction). The deadline row reuses the
   wait_for table with the object as the row key — the key is opaque
   there, and the firing path already cancels the task exactly the way the
   timeout body needs: the delivery lands at the body's next suspension,
   in whatever frame of the task the body is suspended in. */
typedef struct {
    double when;
    int32_t absolute;
} PsTimeout;

void *ps_timeout_new(double delay) {
    PsTimeout *box = calloc(1, sizeof(PsTimeout));
    if (box == NULL) {
        abort();
    }
    box->when = delay;
    box->absolute = 0;
    return box;
}

void *ps_timeout_new_at(double when) {
    PsTimeout *box = ps_timeout_new(when);
    box->absolute = 1;
    return box;
}

void ps_timeout_enter(void *box) {
    if (box == NULL || ps_current_task == NULL) {
        return;
    }
    PsTimeout *tm = (PsTimeout *)box;
    double delay = tm->absolute != 0 ? tm->when - ps_now() : tm->when;
    ps_deadline_arm(ps_current_task, box, delay);
}

/* 1 when the row fired: the cancellation propagating in the body is the
   timeout's own, and the context converts it to TimeoutError. */
int64_t ps_timeout_fired(void *box) {
    return ps_deadline_fired(box);
}

void ps_timeout_leave(void *box) {
    ps_deadline_drop(box);
}

/* Move due timers' frames back onto the ready queue, earliest deadline first
(sleeping past several deadlines fires them in deadline order, like CPython's
timer heap). */
static int32_t ps_fire_due(void) {
    double now = ps_now();
    int32_t fired = 0;
    for (;;) {
        int64_t best = -1;
        for (int64_t i = 0; i < ps_timer_len; i++) {
            if (ps_timers[i].deadline > now) {
                continue;
            }
            if (best == -1) {
                best = i;
                continue;
            }
            int32_t better = ps_timers[i].deadline < ps_timers[best].deadline;
            if (!better && ps_timers[i].deadline == ps_timers[best].deadline) {
                /* Ties break by arm order, like CPython's stable timer heap. */
                better = ps_timers[i].seq < ps_timers[best].seq;
            }
            if (better) {
                best = i;
            }
        }
        if (best == -1) {
            break;
        }
        void *frame = ps_timers[best].frame;
        /* The frame may already own a task (a `create_task` that slept): reuse
           it, so the task survives the suspension. */
        PsTask *task = ps_task_for_frame(frame);
        if (task == NULL) {
            task = calloc(1, sizeof(PsTask));
            if (task == NULL) {
                abort();
            }
            ps_task_of(frame, &task->impl, &task->env);
            task->frame = frame;
            ps_track_task(task);
        }
        ps_ready_push(task);
        fired = 1;
        ps_timers[best] = ps_timers[ps_timer_len - 1];
        ps_timer_len--;
    }
    return fired;
}

/* Put a frame on the ready queue. The frame keeps its task when it has one
(so the task record survives the step), otherwise the loop makes it a task of
its own. */
static void ps_ready_task(void *frame) {
    PsTask *task = ps_task_for_frame(frame);
    if (task == NULL) {
        task = calloc(1, sizeof(PsTask));
        if (task == NULL) {
            abort();
        }
        ps_task_of(frame, &task->impl, &task->env);
        task->frame = frame;
        ps_track_task(task);
    }
    ps_ready_push(task);
}

static int32_t ps_loop_run_finished(void) {
    if (ps_root_frame == NULL || !ps_run_shutdown) {
        return 0;
    }
    for (int64_t i = 0; i < ps_run_shutdown_len; i++) {
        if (!ps_tasks[i]->done) {
            return 0;
        }
    }
    /* Reverse-bridge tasks are not cleanup-created loop internals: even a
       coroutine row that lands after the shutdown snapshot has an external
       future waiting on it, so the run does not finish while it is live. */
    for (int64_t i = 0; i < ps_task_len; i++) {
        if (ps_tasks[i]->future != NULL && !ps_tasks[i]->done) {
            return 0;
        }
    }
    /* `asyncio.run` shutdown also waits for the executor-like external work
       the runtime has already started. Cancelling the awaiting task does not
       kill a `to_thread` worker or a child process. */
    if (ps_threads_pending() || ps_aproc_pending()) {
        return 0;
    }
    /* Closing and the final empty-row test are one lock hold. Without this,
       a producer can append a row after the test but before `ps_loop_close`
       and leave its external future pending forever. Rows accepted earlier
       have already been drained; rows after this point are rejected as a
       closed-loop submission, which is the defined end of the run boundary. */
    pthread_mutex_lock(&ps_bridge_lock);
    int32_t finished = ps_bridge_pending == 0;
    if (finished && ps_loop_current != NULL) {
        ps_loop_current->open = 0;
    }
    pthread_mutex_unlock(&ps_bridge_lock);
    return finished;
}

/* Arm the shutdown boundary when the root completes. The barrier is the
   queue tail at that instant, matching the ordering of CPython's stop
   callback: tasks queued up to it run first, while tasks appended behind it
   meet the cancellation gather instead. */
static void ps_loop_run_shutdown_arm(void) {
    if (ps_root_frame == NULL || ps_run_shutdown || ps_run_shutdown_waiting) {
        return;
    }
    PsTask *root = ps_task_for_frame(ps_root_frame);
    if (root == NULL || !root->done) {
        return;
    }
    ps_run_shutdown_waiting = 1;
    ps_run_shutdown_barrier = ps_ready_tail;
}

/* Start the run shutdown after the barrier task has stepped. */
static void ps_loop_run_shutdown_start(void) {
    if (ps_root_frame == NULL || ps_run_shutdown) {
        return;
    }
    PsTask *root = ps_task_for_frame(ps_root_frame);
    if (root == NULL || !root->done) {
        return;
    }
    ps_run_shutdown_waiting = 0;
    ps_run_shutdown_barrier = NULL;
    ps_run_shutdown = 1;
    ps_run_shutdown_len = ps_task_len;
    for (int64_t i = 0; i < ps_task_len; i++) {
        PsTask *task = ps_tasks[i];
        if (task != root && !task->done) {
            ps_task_cancel(task);
        }
    }
}

/* Drain the ready queue once: every task runs until it suspends (sleep) or
finishes. Then wait for the next timer or external event and repeat. In a
blocking run the end condition is the root task's completion plus the
shutdown cancellation drain, not merely an empty event-source table.
`blocking` picks run-to-completion (1) or a single drain (0). */
static void ps_loop_drive(int32_t blocking) {
    for (;;) {
        if (blocking) {
            ps_loop_run_shutdown_arm();
            if (ps_run_shutdown_waiting && ps_run_shutdown_barrier == NULL) {
                ps_loop_run_shutdown_start();
            }
        }
        /* Expired wait_for deadlines fire before the queue drains: a
           deadline in the past cancels its task and re-queues the awaiter,
           so an awaiter parked on a past deadline never reads a result
           ahead of the timeout. */
        ps_fire_deadlines();
        /* The `to_thread` calls poll here: a worker that finished wakes
           the task that parked on it, so the wakeup lands before the next
           drain. */
        ps_to_thread_pump();
        /* The async subprocess records reap here: a child that exited wakes
           the task parked on its wait(), the same wake-before-drain order. */
        ps_aproc_pump();
        /* Reverse-bridge rows are loop work too: only this thread pops the
           synchronized FIFO, creates coroutine tasks and runs callbacks. Do
           not start shutdown here: rows behind the root-completion barrier
           meet the cancellation gather, and a row racing the snapshot is
           cancelled by the next bridge drain. */
        ps_bridge_drain();
        /* Readiness first: rows the last poll marked fire before the queue
           drains, so a socket with data is read before any timer. */
        for (int64_t i = 0; i < ps_fd_wait_len; i++) {
            if (ps_fd_waits[i].ready && ps_fd_waits[i].task != NULL) {
                PsTask *task = ps_fd_waits[i].task;
                ps_fd_waits[i].task = NULL;
                ps_fd_waits[i].ready = 0;
                ps_ready_push(task);
            }
        }
        while (ps_ready_head != NULL) {
            PsTask *task = ps_ready_head;
            ps_ready_head = task->next;
            if (ps_ready_head == NULL) {
                ps_ready_tail = NULL;
            }
            task->queued = 0;
            void *saved = ps_current_task;
            ps_current_task = task;
            ps_task_step(task);
            ps_current_task = saved;
            if (blocking) {
                ps_loop_run_shutdown_arm();
                if (ps_run_shutdown_waiting
                    && (ps_run_shutdown_barrier == NULL || task == ps_run_shutdown_barrier)) {
                    ps_loop_run_shutdown_start();
                }
            }
        }
        /* The root can complete inside the drain above. Start shutdown before
           choosing the next wait: without this edge the loop would sleep on a
           cancelled task's timer instead of cancelling it first. */
        if (blocking && ps_run_shutdown_waiting && ps_run_shutdown_barrier == NULL) {
            ps_loop_run_shutdown_start();
        }
        if (ps_loop_run_finished()) {
            return;
        }
        if (!blocking) {
            return;
        }
        double earliest = -1.0;
        for (int64_t i = 0; i < ps_timer_len; i++) {
            if (earliest < 0.0 || ps_timers[i].deadline < earliest) {
                earliest = ps_timers[i].deadline;
            }
        }
        for (int64_t i = 0; i < ps_deadline_len; i++) {
            if (ps_deadlines[i].timed_out) {
                continue;
            }
            if (earliest < 0.0 || ps_deadlines[i].deadline < earliest) {
                earliest = ps_deadlines[i].deadline;
            }
        }
        /* The wait: the poller blocks until an fd is ready, the self-pipe
           wakes it, or the timeout (the earliest timer) expires. A loop
           with only timers waits in the kernel instead of sleeping in a
           spin, so an idle loop costs one syscall, not a core. */
        int timeout_ms = -1;
        double now = ps_now();
        if (ps_virtual_clock_on() && earliest >= 0.0) {
            /* Deterministic mode may jump only at a genuinely quiet boundary:
               the ready queue is already empty here, and the reverse-bridge
               input test also has to be empty. While a producer thread is
               awake it may still inject the next scripted row, so the clock
               waits in short real-time slices instead of jumping past that
               row. A producer blocked on a reverse-bridge future is excluded:
               it cannot inject again until the loop makes progress. */
            if (!ps_bridge_inputs_pending()) {
                if (earliest > ps_virtual_now) {
                    ps_virtual_now = earliest;
                }
                timeout_ms = 0;
            } else {
                timeout_ms = 1;
            }
        } else if (earliest >= 0.0 && earliest > now) {
            double wait = earliest - now;
            timeout_ms = (int)(wait * 1000.0);
            if (timeout_ms < 0) {
                timeout_ms = 0;
            }
        } else if (earliest >= 0.0) {
            timeout_ms = 0;
        }
        if (ps_fd_wait_len == 0 && (ps_threads_pending() || ps_aproc_pending()) && !ps_deadlines_pending()
            && ps_timer_len == 0) {
            /* No timer, no fd, but a thread call or a child process is
               running: the loop spins until it finishes (the D3 boundary,
               unchanged). */
            struct timespec pause = {0, 1000000};
            nanosleep(&pause, NULL);
            ps_fire_deadlines();
            continue;
        }
        if (ps_threads_pending() || ps_aproc_pending()) {
            /* A timer, a deadline or an fd wait armed beside a live worker
               or child must not park the pump for the whole gap: cap the
               block at the 1ms the spin above uses, so the pump wakes the
               parked task as soon as the record completes (issue #400). */
            if (timeout_ms < 0 || timeout_ms > 1) {
                timeout_ms = 1;
            }
        }
        if (ps_fd_wait_len > 0) {
            /* The rows scale with the interest: truncating to a fixed stack
               array meant the tasks parked past row 64 were never watched
               and never fired - a silent deadlock at real connection counts
               (#177). The buffer persists across drives, so the growth cost
               is paid once. */
            static PsPollFd *polls = NULL;
            static int64_t polls_cap = 0;
            if (ps_fd_wait_len > polls_cap) {
                int64_t cap = polls_cap == 0 ? 64 : polls_cap;
                while (cap < ps_fd_wait_len) {
                    cap *= 2;
                }
                PsPollFd *grown = realloc(polls, (size_t)cap * sizeof(PsPollFd));
                if (grown != NULL) {
                    polls = grown;
                    polls_cap = cap;
                }
            }
            int count = 0;
            for (int64_t i = 0; i < ps_fd_wait_len && i < polls_cap; i++) {
                if (ps_fd_waits[i].task == NULL) {
                    continue;
                }
                polls[count].fd = ps_fd_waits[i].fd;
                polls[count].events = ps_fd_waits[i].events;
                polls[count].ready = 0;
                count++;
            }
            if (count > 0) {
                int ready = ps_poller_wait(polls, count, timeout_ms);
                if (ready > 0) {
                    ps_fd_waits_fire(polls, count);
                }
            } else if (timeout_ms != 0) {
                /* Every row lost its task between the park and the drive:
                   nothing to wait on. */
                struct timespec pause = {0, 1000000};
                nanosleep(&pause, NULL);
            }
        } else if (timeout_ms != 0) {
            if (ps_loop_bridge_enabled && PS_LOOP_HAS_POLLER) {
                /* Once user code can hold the loop object, a worker can
                   inject the next event at any time. Wait on the self-pipe
                   even with no fd rows; the pipe read end is registered by
                   the poller itself. */
                (void)ps_poller_wait(NULL, 0, timeout_ms);
            } else if (timeout_ms < 0) {
                /* No event row is pending, but the root task is not done:
                   that is a live deadlock, not a completed run. On targets
                   without a poller the 1ms cadence keeps the boundary honest
                   without a spin. */
                struct timespec pause = {0, 1000000};
                nanosleep(&pause, NULL);
            } else {
                /* Timers only: sleep the gap, as before. The poller is not
                   involved because there is no fd to wait for. A live worker
                   or child caps the gap at the pump's 1ms cadence (issue
                   #400): sleeping the whole timer gap would delay the record
                   completion, and a wait_for deadline would fire while the
                   task was already done. */
                double wait = earliest - now;
                if ((ps_threads_pending() || ps_aproc_pending()) && wait > 0.001) {
                    wait = 0.001;
                }
                struct timespec req;
                req.tv_sec = (time_t)wait;
                req.tv_nsec = (long)((wait - (double)req.tv_sec) * 1e9);
                nanosleep(&req, NULL);
            }
        }
        ps_fire_due();
        ps_fire_deadlines();
    }
}

/* `asyncio.sleep(d)` inside a coroutine: arm a timer for the calling frame.
The coroutine suspends right after (the compiler emits the return 0), and the
loop re-queues it when the deadline passes. */
void ps_loop_sleep(void *frame, double delay) {
    ps_arm(frame, delay);
}

/* `asyncio.run(main())`: reset the loop, make the root frame ready, and run
to completion. */
void ps_loop_run_root(void *frame) {
    ps_loop_reset();
    ps_loop_open();
    ps_root_frame = frame;
    ps_ready_task(frame);
    ps_loop_drive(1);
    ps_root_frame = NULL;
    ps_loop_close();
}

/* --- the task lifetime ------------------------------------------------- */

void *ps_task_new(void *frame) {
    PsTask *task = calloc(1, sizeof(PsTask));
    if (task == NULL) {
        abort();
    }
    ps_task_of(frame, &task->impl, &task->env);
    task->frame = frame;
    task->done = 0;
    task->cancelled = 0;
    task->handle = 1;
    task->result = NULL;
    task->result_size = 0;
    task->exc_code = 0;
    task->exc = NULL;
    ps_track_task(task);
    /* The task starts on the next loop iteration, never inline: that is
       CPython's `create_task` semantics. */
    ps_ready_push(task);
    return task;
}

void *ps_task_current(void) {
    return ps_current_task;
}

void ps_task_set_current(void *task) {
    ps_current_task = task;
}

/* `task.done()`: True when the task finished. A task with a pending cancel is
   not done yet: the cancellation is delivered at the task's next step, so
   CPython reports False until then. */
int64_t ps_task_done(void *task) {
    if (task == NULL) {
        return 1;
    }
    PsTask *t = (PsTask *)task;
    if (t->cancelled == 1) {
        return 0;
    }
    return t->done;
}

/* `task.cancel()`: ask the task to stop. The cancel lands on the task's next
   step: a task that is suspended stops there, and a task that has not run yet
   never runs its body. CPython returns True when the cancel landed (the task
   was not already done) and False otherwise. */
int64_t ps_task_cancel(void *task) {
    if (task == NULL) {
        return 0;
    }
    PsTask *t = (PsTask *)task;
    /* Delivered or finished: a cancel does not land again. CPython returns
       True while the request stands (a pending cancel re-requests), False
       once the task is done. */
    if (t->done && t->cancelled != 1) {
        return 0;
    }
    t->cancelled = 1;
    if (t->ran) {
        /* The coroutine is inside its body, parked at some suspension
           point: the cancellation throws into it there — into the
           INNERMOST frame of the await chain, the way CPython's throw
           lands where the coroutine is actually suspended. Walking the
           wait rows from the task's frame down: while the frame awaits a
           child the throw belongs to the child, and the exception then
           propagates back up the chain through the ordinary failure
           channel, so every frame's own `except CancelledError`/`finally`
           runs. A cancel before the first run never enters the body, so
           nothing is stored. */
        void *innermost = t->frame;
        for (int64_t hops = 0; hops < 64; hops++) {
            void *down = NULL;
            for (int64_t i = 0; i < ps_wait_len; i++) {
                if (ps_waits[i].parent == innermost) {
                    down = ps_waits[i].child;
                    break;
                }
            }
            if (down == NULL) {
                break;
            }
            innermost = down;
        }
        ps_cancel_store(innermost);
        /* A frame parked in a gather has its operands in the rows: the
           cancellation of the awaiter cascades to every child, CPython's
           gather contract — the children are cancelled first, and the
           awaiter's own throw delivers at its next step. The recursion
           terminates because the rows are per-frame: a child's own gather
           is keyed by the child's frame, and the cascade reaches it when
           the child's cancel lands. An operand already done reads the
           cancel as a no-op, exactly CPython's late-cancel race. */
        for (int64_t i = 0; i < ps_gather_len; i++) {
            if (ps_gathers[i].frame == innermost && ps_gathers[i].task != NULL) {
                ps_task_cancel(ps_gathers[i].task);
            }
        }
        /* The early wake orphans the park rows of the frame the throw
           lands in: the timer it slept on, the deadline it ran under, the
           descriptor it read. They must not fire later — a sleep(10) row
           would hold the loop open long after the cancelled frame ended
           (CPython exits the moment the loop drains). The chain's own wait
           rows stay: the propagation needs them to wake each parent as the
           failure travels up. If the frame catches the throw and runs on,
           its continuations re-park themselves on the next suspension, so
           nothing the frame still needs is lost. */
        int64_t kept = 0;
        for (int64_t i = 0; i < ps_timer_len; i++) {
            if (ps_timers[i].frame != innermost) {
                ps_timers[kept++] = ps_timers[i];
            }
        }
        ps_timer_len = kept;
        kept = 0;
        for (int64_t i = 0; i < ps_deadline_len; i++) {
            /* Rows keyed by the cancelled TASK carry the timed_out record
               the awaiter reads when the delivery resolves — dropping
               them would turn a wait_for timeout into a silent propagate.
               What dies with the frame is its own outgoing wait_for: the
               deadline it armed as the awaiter of some other task. */
            if (ps_deadlines[i].awaiter != innermost) {
                ps_deadlines[kept++] = ps_deadlines[i];
            }
        }
        ps_deadline_len = kept;
        for (int64_t i = 0; i < ps_fd_wait_len; i++) {
            if (ps_fd_waits[i].task == t) {
                ps_fd_waits[i].task = NULL;
                ps_fd_waits[i].ready = 0;
            }
        }
        /* The frame may also sit in another task's waiter list (it was
           awaiting that task's handle). The throw abandons the await, so
           the registration is stale: when the other task completes later
           its wake would re-drive this frame at whatever suspension it
           reached since — the same corruption an orphaned timer row
           causes. Sweep every task's waiter list for it. */
        for (int64_t i = 0; i < ps_task_len; i++) {
            PsTask *other = ps_tasks[i];
            int64_t wkept = 0;
            for (int64_t j = 0; j < other->waiter_len; j++) {
                if (other->waiters[j] != t->frame) {
                    other->waiters[wkept++] = other->waiters[j];
                }
            }
            other->waiter_len = wkept;
        }
        /* The chain above the innermost frame does not wake by itself: the
           rows park the parents until their child completes, and the
           completion is what carries the exception up. The task still
           re-queues below — its step re-polls, finds the child unresolved
           and parks again unless the throw already reached it. */
    }
    /* The delivery lands at the task's next step, so the loop has to look
       at it again: re-queue it right away. The step resumes the frame,
       which either absorbs the throw or ends cancelled. */
    if (!t->queued) {
        ps_ready_push(t);
    }
    return 1;
}

/* `task.cancelled()`: True once the cancellation has been delivered. A cancel
   that has not landed yet (the task is still running) reads False, like
   CPython's: the flag only flips when the task actually stops. */
int64_t ps_task_cancelled(void *task) {
    if (task == NULL) {
        return 0;
    }
    return ((PsTask *)task)->cancelled == 2;
}

/* `await task`: park the calling frame until the task completes. The task
   may already be done, in which case the caller does not park at all.
   Return: 1 done, 0 parked, 2 done and failed (ps_task_failure re-raises
   it), 3 the task was cancelled (the caller raises CancelledError instead
   of reading a result). */
int64_t ps_task_await(void *task, void *frame) {
    if (task == NULL) {
        return 1;
    }
    PsTask *t = (PsTask *)task;
    if (t->done) {
        /* The outcome reads the final state: a delivered cancellation
           answers 3, a failure 2, a plain completion 1 — a pending cancel
           (cancelled == 1) is not done yet, so the awaiter parks and reads
           the outcome when the delivery resolves. */
        if (t->cancelled) {
            return 3;
        }
        return t->exc != NULL ? 2 : 1;
    }
    ps_task_add_waiter(t, frame);
    return 0;
}

/* Re-raise the failure a task handle holds, in the awaiting frame. The
   awaiter runs this inside its own resume body, so its try outline sees the
   exception exactly where CPython's awaiter would. */
void ps_task_failure(void *task) {
    if (task == NULL) {
        return;
    }
    PsTask *t = (PsTask *)task;
    if (t->exc != NULL) {
        ps_raise_exc(t->exc);
    }
}

/* Read the result the task's coroutine produced. The frame's field 2 is
   `.ps_result` (field 0 `.ps_state`, field 1 `.ps_task` — the layout coro.py
   guarantees), and `size` is the element size the caller's type carries. */
void ps_task_result(void *task, int64_t size, void *out) {
    if (task == NULL || out == NULL || size <= 0) {
        return;
    }
    PsTask *t = (PsTask *)task;
    memcpy(out, (char *)t->frame + 24, (size_t)size);
}

/* --- gather (issue #1812) ------------------------------------------------- */

/* `asyncio.gather(c1, ...)` composes instead of driving: every coroutine is
   a task on the shared loop, and the awaiting frame parks on all of them
   the way `await task` parks on one. The rows keyed by the frame are the
   gather's operand list; they live from the arm to the outcome read, and
   a frame has at most one gather in flight, so the frame key is the whole
   key. */

void ps_gather_arm(void *frame, void *task) {
    if (ps_gather_len >= 256) {
        abort();
    }
    ps_gathers[ps_gather_len].frame = frame;
    ps_gathers[ps_gather_len].task = task;
    ps_gather_len++;
}

/* Scan the frame's operands: 2 when a child failed, 3 when a child ended
   cancelled, 1 when every child completed, 0 when something is still
   running. The failure answers before the completion scan because CPython's
   gather propagates the first exception as soon as it lands — the other
   children keep running, and the awaiter reads the outcome now. On the 0
   the frame is parked on every child still running, so the first completion
   wakes it. */
int64_t ps_gather_park(void *frame) {
    int32_t running = 0;
    for (int64_t i = 0; i < ps_gather_len; i++) {
        if (ps_gathers[i].frame != frame) {
            continue;
        }
        PsTask *t = (PsTask *)ps_gathers[i].task;
        if (t == NULL || !t->done) {
            running = 1;
            continue;
        }
        if (t->exc != NULL) {
            return 2;
        }
        if (t->cancelled) {
            return 3;
        }
    }
    if (!running) {
        return 1;
    }
    for (int64_t i = 0; i < ps_gather_len; i++) {
        if (ps_gathers[i].frame != frame) {
            continue;
        }
        PsTask *t = (PsTask *)ps_gathers[i].task;
        if (t != NULL && !t->done) {
            ps_task_add_waiter(t, frame);
        }
    }
    return 0;
}

/* Re-raise the first failure among the frame's operands, in the awaiting
   frame — the same shape `ps_task_failure` gives `await task`. */
void ps_gather_failure(void *frame) {
    for (int64_t i = 0; i < ps_gather_len; i++) {
        if (ps_gathers[i].frame != frame) {
            continue;
        }
        PsTask *t = (PsTask *)ps_gathers[i].task;
        if (t != NULL && t->exc != NULL) {
            ps_raise_exc(t->exc);
        }
    }
}

/* The outcome consumed the operand list: a later gather in the same frame
   arms its own rows. */
void ps_gather_drop(void *frame) {
    int64_t out = 0;
    for (int64_t i = 0; i < ps_gather_len; i++) {
        if (ps_gathers[i].frame != frame) {
            ps_gathers[out++] = ps_gathers[i];
        }
    }
    ps_gather_len = out;
}

/* --- wait_for (stage D2) -------------------------------------------------- */

/* `asyncio.wait_for(aw, d)`: run the awaitable's task under a deadline. 1
   when the task is already done (the caller reads the result straight away);
   otherwise a deadline row is armed and the awaiting frame parks on the task,
   exactly like `await task`. */
int64_t ps_task_wait_for(void *task, double delay, void *frame) {
    if (task == NULL) {
        return 1;
    }
    PsTask *t = (PsTask *)task;
    if (t->done) {
        return 1;
    }
    ps_deadline_arm(t, frame, delay);
    ps_task_add_waiter(t, frame);
    return 0;
}

/* The outcome the awaiting frame reads on re-entry: 0 the task completed, 1
   the deadline fired first — the task was cancelled and the caller raises
   TimeoutError. Either way the frame's rows are dropped, so a later wait in
   the same frame starts clean. */
int64_t ps_task_wait_outcome(void *task, void *frame) {
    int32_t fired = ps_deadline_fired(frame);
    ps_deadline_drop(frame);
    if (fired && task != NULL) {
        /* The task absorbed the cancellation the deadline sent and
           completed normally: the timeout does not raise — the awaiter
           reads the result, CPython's wait_for over a task that swallows
           the cancel. */
        PsTask *t = (PsTask *)task;
        if (t->done && t->cancelled == 0 && t->exc == NULL) {
            return 0;
        }
    }
    return fired;
}
