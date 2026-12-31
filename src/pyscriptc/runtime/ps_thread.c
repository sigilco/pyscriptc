/* Threading primitives phase 1: Lock, RLock, get_ident, current thread.

The design doc (2026-10-21-async-threads-design.md, P2a) keeps phase 1
single-thread-correct: no Thread creation, no Condition, no Event. The locks
are still real pthread mutexes, so acquire/release is a full barrier pair and
the phase 2 work can share the same records unchanged.

The compiled-program side sees one opaque pointer, like `collections.deque`:
the value of `threading.Lock()` is the address of the record below, and the
emitted IR never depends on the pthread_mutex_t layout.
*/

#include "ps_rt.h"
#include "ps_rc.h"

#include <errno.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct PsLockRec {
    pthread_mutex_t mutex;
    int64_t owner;
    int64_t depth;
    int64_t recursive;
} PsLockRec;

static int64_t ps_thread_id(void) {
    /* pthread_t is an opaque handle; on every supported target it fits in a
       pointer. The value only has to be stable per live thread and distinct
       across live threads, which is what CPython promises for get_ident. */
    return (int64_t)(uintptr_t)pthread_self();
}

static PsLockRec *ps_lock_of(void *box) {
    if (box == NULL) {
        ps_raise_cstr(PS_RUNTIME, "lock is not initialized");
    }
    return (PsLockRec *)box;
}

void *ps_lock_new(int64_t recursive) {
    PsLockRec *rec = (PsLockRec *)calloc(1, sizeof(PsLockRec));
    if (rec == NULL) {
        ps_raise_cstr(PS_RUNTIME, "out of memory");
    }
    if (pthread_mutex_init(&rec->mutex, NULL) != 0) {
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create a lock");
    }
    rec->owner = 0;
    rec->depth = 0;
    rec->recursive = recursive ? 1 : 0;
    return rec;
}

/* `block` is 1 for the blocking acquire, 0 for acquire(False). `timeout_ns`
   < 0 means no timeout; 0 means fail immediately when the mutex is held.

   The timed form polls trylock in 1 ms slices against a monotonic deadline:
   pthread_mutex_timedlock is a POSIX option macOS does not ship, and phase 1
   has one thread, so a held lock under a timeout is the only case that can
   reach the loop at all. */
int32_t ps_lock_acquire(void *box, int64_t block, int64_t timeout_ns) {
    PsLockRec *rec = ps_lock_of(box);
    int64_t me = ps_thread_id();
    if (rec->recursive && rec->owner == me) {
        rec->depth += 1;
        return 1;
    }
    if (!block) {
        int status = pthread_mutex_trylock(&rec->mutex);
        if (status == EBUSY || status == EAGAIN) {
            return 0;
        }
        if (status != 0) {
            ps_raise_cstr(PS_RUNTIME, "cannot lock the lock");
        }
        rec->owner = me;
        rec->depth = 1;
        return 1;
    }
    if (timeout_ns < 0) {
        if (pthread_mutex_lock(&rec->mutex) != 0) {
            ps_raise_cstr(PS_RUNTIME, "cannot lock the lock");
        }
        rec->owner = me;
        rec->depth = 1;
        return 1;
    }
    struct timespec start;
    if (clock_gettime(CLOCK_MONOTONIC, &start) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot read the clock for the lock timeout");
    }
    for (;;) {
        int status = pthread_mutex_trylock(&rec->mutex);
        if (status == 0) {
            rec->owner = me;
            rec->depth = 1;
            return 1;
        }
        if (status != EBUSY && status != EAGAIN) {
            ps_raise_cstr(PS_RUNTIME, "cannot lock the lock");
        }
        struct timespec now;
        if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
            ps_raise_cstr(PS_RUNTIME, "cannot read the clock for the lock timeout");
        }
        int64_t elapsed = (now.tv_sec - start.tv_sec) * 1000000000 + (now.tv_nsec - start.tv_nsec);
        if (elapsed >= timeout_ns) {
            return 0;
        }
        struct timespec pause = {0, 1000000};
        if (timeout_ns - elapsed < 1000000) {
            pause.tv_nsec = (long)(timeout_ns - elapsed);
        }
        while (nanosleep(&pause, &pause) != 0) {
            if (errno != EINTR) {
                ps_raise_cstr(PS_RUNTIME, "lock wait failed");
            }
        }
    }
}

void ps_lock_release(void *box) {
    PsLockRec *rec = ps_lock_of(box);
    if (rec->owner != ps_thread_id() || rec->depth <= 0) {
        ps_raise_cstr(PS_RUNTIME, "release unlocked lock");
    }
    if (rec->recursive) {
        rec->depth -= 1;
        if (rec->depth > 0) {
            return;
        }
    }
    rec->owner = 0;
    rec->depth = 0;
    if (pthread_mutex_unlock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot unlock the lock");
    }
}

int32_t ps_lock_locked(void *box) {
    return ps_lock_of(box)->owner != 0 ? 1 : 0;
}

int64_t ps_thread_ident(void) {
    return ps_thread_id();
}

/* The compiled program runs on the main thread; CPython names it MainThread.
   Phase 2 replaces this with a per-thread record. */
void ps_thread_name(PsBuf *out) {
    ps_buf_copy(out, "MainThread", 10);
}

int64_t ps_thread_active_count(void) {
    return 1;
}

/* ----- phase 2: Thread, Event, Condition, Semaphore ------------------------

   The record layout is the compiler's business, not the user's: every value
   is one opaque pointer, like `collections.deque`.

   A thread's target is a callable pair {impl, env}. The trampoline calls
   `impl(env)` inside the runtime's try machinery, so an exception raised in
   the target unwinds into the thread's own root frame instead of killing
   the process with an abort.

   The record's join latch is a mutex plus a condition: `start()` takes the
   mutex and marks the thread live, the trampoline re-takes the mutex, marks
   the thread done and signals, and `join()` waits on the condition until the
   flag flips. A plain mutex cannot be the latch, because the waiter and the
   signaller are different threads and pthread mutexes must be unlocked by
   their owner; ThreadSanitizer rejects the cross-thread unlock that the old
   latch performed. A condition also gives `join(timeout)` a timed wait
   instead of a poll loop. */
typedef struct PsThreadRec {
    pthread_mutex_t lock;
    pthread_cond_t done;
    pthread_t handle;
    void *pair;      /* {impl, env} */
    char *name;
    int64_t daemon;
    int64_t started;
    int64_t alive;
    int64_t failed;
    int64_t delay_ns;   /* threading.Timer: the wait before the body fires */
    int64_t cancelled;  /* threading.Timer: cancel() before the fire skips it */
} PsThreadRec;

/* The callable pair and the try machinery live in ps_rt.c. */
typedef int32_t (*ps_try_fn)(void *);

extern int32_t ps_try_call(ps_try_fn fn, void *env, int32_t *flow);
extern void *ps_alloc(int64_t n);
extern void ps_report_current(const char *prefix);

/* The pair's impl is env-first: `impl(env)`. */
typedef void (*ps_call_fn)(void *env);

static int64_t ps_active_threads = 0;
static pthread_mutex_t ps_active_lock = PTHREAD_MUTEX_INITIALIZER;

/* The registry of every started thread, for the exit-time join (#2061).
   Memory is never freed in this runtime, so the nodes and the records they
   point at can live in the list forever; the walk re-reads the alive flag
   under each record's own lock instead of trusting a snapshot. */
typedef struct PsThreadReg {
    void *rec;
    struct PsThreadReg *next;
} PsThreadReg;

static PsThreadReg *ps_thread_registry = NULL;

/* The body the root frame runs. ps_try_call pushes this thread's first
   PsJmp, so an exception in the target unwinds here instead of reaching
   ps_deliver's exit(1), which would kill the whole process. */
static int32_t ps_thread_body(void *arg) {
    PsThreadRec *rec = (PsThreadRec *)arg;
    void *pair = rec->pair;
    void **slots = (void **)pair;
    ps_call_fn impl = (ps_call_fn)slots[0];
    impl(slots[1]);
    return 0;
}

static void *ps_thread_trampoline(void *arg) {
    PsThreadRec *rec = (PsThreadRec *)arg;
    int32_t flow = 0;
    /* Detach self: the record's condition is the join, not pthread_join, so
       the pthread has to release its own stack and its TSan bookkeeping when
       it exits. Detaching from inside the thread avoids the race with the
       creator, where the thread could already be gone. */
    pthread_detach(pthread_self());
    /* threading.Timer (#1819): the body fires after the interval unless
       cancel() landed first. The wait rides the record's own lock/done pair:
       cancel broadcasts, so the sleeper wakes early and reads the flag; a
       timeout means fire. The completion broadcast cannot confuse the wait -
       completion is only published after the body, which has not run yet. */
    int skip_body = 0;
    if (rec->delay_ns > 0) {
        struct timespec deadline;
        clock_gettime(CLOCK_REALTIME, &deadline);
        deadline.tv_sec += (time_t)(rec->delay_ns / 1000000000);
        deadline.tv_nsec += (long)(rec->delay_ns % 1000000000);
        if (deadline.tv_nsec >= 1000000000) {
            deadline.tv_sec += 1;
            deadline.tv_nsec -= 1000000000;
        }
        pthread_mutex_lock(&rec->lock);
        while (!rec->cancelled) {
            int status = pthread_cond_timedwait(&rec->done, &rec->lock, &deadline);
            if (status == ETIMEDOUT) {
                break;
            }
            if (status != 0 && status != EINTR) {
                break;
            }
        }
        skip_body = rec->cancelled ? 1 : 0;
        pthread_mutex_unlock(&rec->lock);
    }
    /* The root frame: CPython's excepthook prints and keeps the process
       running, so the joiner sees the report on stderr and the main thread
       keeps its own exit code. */
    if (!skip_body && ps_try_call(ps_thread_body, rec, &flow) != 0) {
        rec->failed = 1;
        char prefix[128];
        snprintf(prefix, sizeof prefix, "Exception in thread %s:", rec->name);
        ps_report_current(prefix);
    }
    /* Publish completion: mark the record done and wake the joiner. */
    pthread_mutex_lock(&rec->lock);
    rec->alive = 0;
    pthread_cond_broadcast(&rec->done);
    pthread_mutex_unlock(&rec->lock);
    pthread_mutex_lock(&ps_active_lock);
    ps_active_threads -= 1;
    pthread_mutex_unlock(&ps_active_lock);
    return NULL;
}

void *ps_thread_new(void *pair, int64_t daemon, const char *name) {
    PsThreadRec *rec = (PsThreadRec *)calloc(1, sizeof(PsThreadRec));
    if (rec == NULL) {
        ps_raise_cstr(PS_RUNTIME, "out of memory");
    }
    if (pthread_mutex_init(&rec->lock, NULL) != 0) {
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create a thread");
    }
    if (pthread_cond_init(&rec->done, NULL) != 0) {
        pthread_mutex_destroy(&rec->lock);
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create a thread");
    }
    rec->pair = pair;
    rec->daemon = daemon ? 1 : 0;
    rec->started = 0;
    rec->alive = 0;
    rec->name = strdup(name != NULL ? name : "Thread");
    if (rec->name == NULL) {
        ps_raise_cstr(PS_RUNTIME, "out of memory");
    }
    return rec;
}

static PsThreadRec *ps_thread_of(void *box) {
    if (box == NULL) {
        ps_raise_cstr(PS_RUNTIME, "thread is not initialized");
    }
    return (PsThreadRec *)box;
}

void ps_thread_start2(void *box) {
    PsThreadRec *rec = ps_thread_of(box);
    pthread_mutex_lock(&rec->lock);
    if (rec->started) {
        pthread_mutex_unlock(&rec->lock);
        ps_raise_cstr(PS_RUNTIME, "threads can only be started once");
    }
    rec->started = 1;
    rec->alive = 1;
    pthread_mutex_unlock(&rec->lock);
    pthread_mutex_lock(&ps_active_lock);
    ps_active_threads += 1;
    pthread_mutex_unlock(&ps_active_lock);
    ps_rc_note_thread();
    if (pthread_create(&rec->handle, NULL, ps_thread_trampoline, rec) != 0) {
        pthread_mutex_lock(&ps_active_lock);
        ps_active_threads -= 1;
        pthread_mutex_unlock(&ps_active_lock);
        pthread_mutex_lock(&rec->lock);
        rec->started = 0;
        rec->alive = 0;
        pthread_mutex_unlock(&rec->lock);
        ps_raise_cstr(PS_RUNTIME, "cannot start a new thread");
    }
    PsThreadReg *node = (PsThreadReg *)calloc(1, sizeof(PsThreadReg));
    if (node != NULL) {
        node->rec = rec;
        pthread_mutex_lock(&ps_active_lock);
        node->next = ps_thread_registry;
        ps_thread_registry = node;
        pthread_mutex_unlock(&ps_active_lock);
    }
}

/* The exit-time join (#2061): CPython blocks interpreter shutdown until
   non-daemon threads finish, so every process-exit path walks the registry
   and joins each alive non-daemon thread, looping until quiet because a
   joined thread may itself have spawned more. Daemon threads are never
   joined - they die with the exit, as under CPython.

   Deadlock rules: the walk never joins while holding the registry lock,
   and a thread exiting through these paths skips itself (a join of self
   would never return). The record outlives its thread, so the join target
   stays valid across the unlock. */
void ps_thread_join2(void *box, int64_t timeout_ns);

void ps_thread_join_nondaemon(void) {
    int64_t self = (int64_t)(uintptr_t)pthread_self();
    for (;;) {
        PsThreadRec *target = NULL;
        pthread_mutex_lock(&ps_active_lock);
        PsThreadReg *node = ps_thread_registry;
        while (node != NULL) {
            PsThreadRec *rec = (PsThreadRec *)node->rec;
            pthread_mutex_lock(&rec->lock);
            int64_t alive = rec->alive;
            pthread_mutex_unlock(&rec->lock);
            if (alive && !rec->daemon && (int64_t)(uintptr_t)rec->handle != self) {
                target = rec;
                break;
            }
            node = node->next;
        }
        pthread_mutex_unlock(&ps_active_lock);
        if (target == NULL) {
            return;
        }
        ps_thread_join2(target, -1);
    }
}

void ps_thread_join2(void *box, int64_t timeout_ns) {
    PsThreadRec *rec = ps_thread_of(box);
    pthread_mutex_lock(&rec->lock);
    if (!rec->started) {
        pthread_mutex_unlock(&rec->lock);
        ps_raise_cstr(PS_RUNTIME, "cannot join thread before it is started");
    }
    if (timeout_ns == 0) {
        pthread_mutex_unlock(&rec->lock);
        return;
    }
    if (timeout_ns < 0) {
        while (rec->alive) {
            pthread_cond_wait(&rec->done, &rec->lock);
        }
        pthread_mutex_unlock(&rec->lock);
        return;
    }
    struct timespec deadline;
    clock_gettime(CLOCK_REALTIME, &deadline);
    deadline.tv_sec += (time_t)(timeout_ns / 1000000000);
    deadline.tv_nsec += (long)(timeout_ns % 1000000000);
    if (deadline.tv_nsec >= 1000000000) {
        deadline.tv_sec += 1;
        deadline.tv_nsec -= 1000000000;
    }
    while (rec->alive) {
        int status = pthread_cond_timedwait(&rec->done, &rec->lock, &deadline);
        if (status == ETIMEDOUT) {
            break;
        }
        if (status != 0 && status != EINTR) {
            pthread_mutex_unlock(&rec->lock);
            ps_raise_cstr(PS_RUNTIME, "cannot wait for the thread");
        }
    }
    pthread_mutex_unlock(&rec->lock);
}

int32_t ps_thread_is_alive2(void *box) {
    PsThreadRec *rec = ps_thread_of(box);
    pthread_mutex_lock(&rec->lock);
    int32_t alive = rec->alive ? 1 : 0;
    pthread_mutex_unlock(&rec->lock);
    return alive;
}

int32_t ps_thread_daemon(void *box) {
    return ps_thread_of(box)->daemon ? 1 : 0;
}

void ps_thread_name2(void *box, PsBuf *out) {
    PsThreadRec *rec = ps_thread_of(box);
    ps_buf_copy(out, rec->name, (int64_t)strlen(rec->name));
}

int64_t ps_thread_active_count2(void) {
    pthread_mutex_lock(&ps_active_lock);
    int64_t count = ps_active_threads + 1;
    pthread_mutex_unlock(&ps_active_lock);
    return count;
}

/* Worker threads only, without the main thread counted by the public
   threading.active_count surface. The asyncio deterministic-clock bridge uses
   this as a conservative count of threads that may still inject loop work. */
int64_t ps_thread_worker_count(void) {
    pthread_mutex_lock(&ps_active_lock);
    int64_t count = ps_active_threads;
    pthread_mutex_unlock(&ps_active_lock);
    return count;
}

/* ----- Condition ---------------------------------------------------------- */

typedef struct PsCondRec {
    pthread_mutex_t mutex;
    pthread_cond_t cond;
} PsCondRec;

void ps_cond_init(void *mem) {
    PsCondRec *rec = (PsCondRec *)mem;
    if (pthread_mutex_init(&rec->mutex, NULL) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot create a condition");
    }
    if (pthread_cond_init(&rec->cond, NULL) != 0) {
        pthread_mutex_destroy(&rec->mutex);
        ps_raise_cstr(PS_RUNTIME, "cannot create a condition");
    }
}

static PsCondRec *ps_cond_of(void *box) {
    if (box == NULL) {
        ps_raise_cstr(PS_RUNTIME, "condition is not initialized");
    }
    return (PsCondRec *)box;
}

int32_t ps_cond_acquire(void *box) {
    PsCondRec *rec = ps_cond_of(box);
    if (pthread_mutex_lock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot lock the condition");
    }
    return 1;
}

void ps_cond_release(void *box) {
    PsCondRec *rec = ps_cond_of(box);
    if (pthread_mutex_unlock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot unlock the condition");
    }
}

/* The predicate re-check loop is user code (`while not ready: cond.wait()`),
   so the runtime waits exactly once per call, like CPython's. A timeout of
   -1 blocks forever. */
int32_t ps_cond_wait(void *box, int64_t timeout_ns) {
    PsCondRec *rec = ps_cond_of(box);
    if (timeout_ns < 0) {
        if (pthread_cond_wait(&rec->cond, &rec->mutex) != 0) {
            ps_raise_cstr(PS_RUNTIME, "condition wait failed");
        }
        return 1;
    }
    /* pthread_cond_timedwait takes a wall-clock deadline. The monotonic
       clock is what the timeout is measured against, so the wait runs in
       slices against the monotonic deadline. */
    struct timespec start;
    clock_gettime(CLOCK_MONOTONIC, &start);
    for (;;) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        int64_t elapsed = (now.tv_sec - start.tv_sec) * 1000000000 + (now.tv_nsec - start.tv_nsec);
        if (elapsed >= timeout_ns) {
            return 0;
        }
        int64_t left = timeout_ns - elapsed;
        struct timespec slice = {0, 1000000};
        if (left < 1000000) {
            slice.tv_nsec = (long)left;
        }
        nanosleep(&slice, NULL);
    }
}

static void ps_cond_notify_all_impl(void *box);

void ps_cond_notify(void *box) {
    ps_cond_notify_all_impl(box);
}

void ps_cond_notify_all(void *box) {
    ps_cond_notify_all_impl(box);
}

static void ps_cond_notify_all_impl(void *box) {
    PsCondRec *rec = ps_cond_of(box);
    pthread_cond_broadcast(&rec->cond);
}

/* ----- Semaphore ---------------------------------------------------------- */

typedef struct PsSemRec {
    pthread_mutex_t mutex;
    pthread_cond_t cond;
    int64_t value;
} PsSemRec;

void *ps_sem_new(int64_t value) {
    PsSemRec *rec = (PsSemRec *)calloc(1, sizeof(PsSemRec));
    if (rec == NULL) {
        ps_raise_cstr(PS_RUNTIME, "out of memory");
    }
    if (pthread_mutex_init(&rec->mutex, NULL) != 0) {
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create a semaphore");
    }
    if (pthread_cond_init(&rec->cond, NULL) != 0) {
        pthread_mutex_destroy(&rec->mutex);
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create a semaphore");
    }
    if (value < 0) {
        ps_raise_cstr(PS_VALUE, "semaphore initial value must be >= 0");
    }
    rec->value = value;
    return rec;
}

static PsSemRec *ps_sem_of(void *box) {
    if (box == NULL) {
        ps_raise_cstr(PS_RUNTIME, "semaphore is not initialized");
    }
    return (PsSemRec *)box;
}

int32_t ps_sem_acquire(void *box, int64_t blocking, int64_t timeout_ns) {
    PsSemRec *rec = ps_sem_of(box);
    if (!blocking) {
        if (pthread_mutex_lock(&rec->mutex) != 0) {
            ps_raise_cstr(PS_RUNTIME, "cannot lock the semaphore");
        }
        int got = rec->value > 0;
        if (got) {
            rec->value -= 1;
        }
        pthread_mutex_unlock(&rec->mutex);
        return got ? 1 : 0;
    }
    struct timespec start;
    clock_gettime(CLOCK_MONOTONIC, &start);
    for (;;) {
        if (pthread_mutex_lock(&rec->mutex) != 0) {
            ps_raise_cstr(PS_RUNTIME, "cannot lock the semaphore");
        }
        if (rec->value > 0) {
            rec->value -= 1;
            pthread_mutex_unlock(&rec->mutex);
            return 1;
        }
        pthread_mutex_unlock(&rec->mutex);
        if (timeout_ns == 0) {
            return 0;
        }
        if (timeout_ns > 0) {
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            int64_t elapsed = (now.tv_sec - start.tv_sec) * 1000000000 + (now.tv_nsec - start.tv_nsec);
            if (elapsed >= timeout_ns) {
                return 0;
            }
        }
        struct timespec pause = {0, 1000000};
        nanosleep(&pause, NULL);
    }
}

void ps_sem_release(void *box) {
    PsSemRec *rec = ps_sem_of(box);
    if (pthread_mutex_lock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot lock the semaphore");
    }
    rec->value += 1;
    pthread_cond_signal(&rec->cond);
    pthread_mutex_unlock(&rec->mutex);
}

int64_t ps_sem_value(void *box) {
    PsSemRec *rec = ps_sem_of(box);
    if (pthread_mutex_lock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot lock the semaphore");
    }
    int64_t value = rec->value;
    pthread_mutex_unlock(&rec->mutex);
    return value;
}

/* ----- Event -------------------------------------------------------------- */

typedef struct PsEventRec {
    pthread_mutex_t mutex;
    pthread_cond_t cond;
    int64_t flag;
} PsEventRec;

void *ps_event_new(void) {
    PsEventRec *rec = (PsEventRec *)calloc(1, sizeof(PsEventRec));
    if (rec == NULL) {
        ps_raise_cstr(PS_RUNTIME, "out of memory");
    }
    if (pthread_mutex_init(&rec->mutex, NULL) != 0) {
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create an event");
    }
    if (pthread_cond_init(&rec->cond, NULL) != 0) {
        pthread_mutex_destroy(&rec->mutex);
        free(rec);
        ps_raise_cstr(PS_RUNTIME, "cannot create an event");
    }
    rec->flag = 0;
    return rec;
}

static PsEventRec *ps_event_of(void *box) {
    if (box == NULL) {
        ps_raise_cstr(PS_RUNTIME, "event is not initialized");
    }
    return (PsEventRec *)box;
}

int32_t ps_event_is_set(void *box) {
    PsEventRec *rec = ps_event_of(box);
    if (pthread_mutex_lock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot lock the event");
    }
    int32_t set = rec->flag ? 1 : 0;
    if (pthread_mutex_unlock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot unlock the event");
    }
    return set;
}

void ps_event_set(void *box) {
    PsEventRec *rec = ps_event_of(box);
    if (pthread_mutex_lock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot lock the event");
    }
    rec->flag = 1;
    pthread_cond_broadcast(&rec->cond);
    pthread_mutex_unlock(&rec->mutex);
}

void ps_event_clear(void *box) {
    PsEventRec *rec = ps_event_of(box);
    if (pthread_mutex_lock(&rec->mutex) != 0) {
        ps_raise_cstr(PS_RUNTIME, "cannot lock the event");
    }
    rec->flag = 0;
    pthread_mutex_unlock(&rec->mutex);
}

int32_t ps_event_wait(void *box, int64_t timeout_ns) {
    PsEventRec *rec = ps_event_of(box);
    struct timespec start;
    clock_gettime(CLOCK_MONOTONIC, &start);
    for (;;) {
        if (pthread_mutex_lock(&rec->mutex) != 0) {
            ps_raise_cstr(PS_RUNTIME, "cannot lock the event");
        }
        if (rec->flag) {
            pthread_mutex_unlock(&rec->mutex);
            return 1;
        }
        pthread_mutex_unlock(&rec->mutex);
        if (timeout_ns == 0) {
            return 0;
        }
        if (timeout_ns > 0) {
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            int64_t elapsed = (now.tv_sec - start.tv_sec) * 1000000000 + (now.tv_nsec - start.tv_nsec);
            if (elapsed >= timeout_ns) {
                return 0;
            }
        }
        struct timespec pause = {0, 1000000};
        nanosleep(&pause, NULL);
    }
}

/* threading.Timer (#1819): a thread whose body waits the interval first.
   The record is the thread record with delay_ns set; start, join, is_alive
   and the exit-time registry ride the unmodified thread machinery. */
void *ps_timer_new(void *pair, double secs, int64_t daemon, const char *name) {
    void *box = ps_thread_new(pair, daemon, name);
    PsThreadRec *rec = (PsThreadRec *)box;
    /* CPython floors a negative interval at zero: the timer fires at once. */
    if (secs <= 0.0) {
        rec->delay_ns = 0;
    } else {
        rec->delay_ns = (int64_t)(secs * 1000000000.0);
    }
    rec->cancelled = 0;
    return box;
}

/* cancel() after the fire is a no-op in CPython: the flag is only read
   before the body runs, so a late write lands nowhere. */
void ps_timer_cancel(void *box) {
    PsThreadRec *rec = ps_thread_of(box);
    pthread_mutex_lock(&rec->lock);
    rec->cancelled = 1;
    pthread_cond_broadcast(&rec->done);
    pthread_mutex_unlock(&rec->lock);
}
/* `thread.daemon = flag` (issue #1819, the Timer shape): CPython raises
   RuntimeError on an active thread - the same fence, honestly. */
void ps_thread_set_daemon(void *box, int64_t flag) {
    PsThreadRec *rec = ps_thread_of(box);
    pthread_mutex_lock(&rec->lock);
    if (rec->alive) {
        pthread_mutex_unlock(&rec->lock);
        ps_raise_cstr(PS_RUNTIME, "cannot set daemon status of active thread");
    }
    rec->daemon = flag ? 1 : 0;
    pthread_mutex_unlock(&rec->lock);
}

static char *ps_thread_cstr(int64_t n, const char *s) {
    /* Thread names stay in the record's plain cstring economy; reads copy
       through backing at the attribute boundary. */
    char *text = (char *)malloc((size_t)n + 1);
    if (text == NULL) {
        ps_raise_cstr(PS_RUNTIME, "out of memory");
    }
    memcpy(text, s, (size_t)n);
    text[n] = '\0';
    return text;
}

/* `thread.name = text`: the record copies the name, replacing the old. */
void ps_thread_set_name(void *box, int64_t n, const char *s) {
    PsThreadRec *rec = ps_thread_of(box);
    char *text = ps_thread_cstr(n, s);
    pthread_mutex_lock(&rec->lock);
    free(rec->name);
    rec->name = text;
    pthread_mutex_unlock(&rec->lock);
}

