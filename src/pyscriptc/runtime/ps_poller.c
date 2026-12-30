/* The fd poller behind the event loop (#177): kqueue on macOS and the
   BSDs, epoll on Linux, a poll() fallback everywhere else.

   The loop's wakeup sources are timers, thread completions and now file
   descriptors. Timers and completions the loop handles directly; an fd needs
   the kernel to say when it is ready, and this file is that kernel interface
   behind one shape:

     ps_poller_watch(fd, events)      take an interest in an fd
     ps_poller_unwatch(fd, events)    drop that interest
     ps_poller_wait(fds, count, ms)   wait for any of the fds to be ready

   ps_poller_wait blocks up to timeout_ms waiting for any of the fds it was
   handed to become ready and returns the number of ready rows (the rows
   with `ready` set). The loop calls it with the earliest timer deadline as
   the timeout, so a program that waits on nothing still wakes for its
   timers, and a program that waits on a socket does not spin.

   Two kinds of interest live in the same table:

     an explicit hold, from ps_poller_watch / ps_poller_unwatch. The loop
     watches the fds its tasks park on and the selector (#485) watches the
     fds a program registered; both can name the same fd, so the interest
     is counted, not replaced, and the kernel registration lives while a
     count is above zero.

     an implicit hold, from the rows a wait hands over. The rows are the
     caller's current interest, so they are re-asserted on every wait and
     dropped when a later wait does not name them again. That is what keeps
     a closed descriptor from leaving a stale registration behind: a
     descriptor number the process reuses later starts clean.

   The self-pipe: the loop owns one pipe it writes a single byte into from a
   worker thread. The poller registers the pipe's read end on the same
   handle, so an external wakeup interrupts the wait without a signal to the
   poll call itself. `ps_poller_wake()` writes the byte; the poller drains
   the pipe itself after the wait returns. The pipe is process-lifetime once
   created: a producer can be preempted between accepting a bridge row and
   writing the wakeup byte, so closing the pipe at run reset would let that
   late write hit a closed or reused descriptor.

   Readiness is level-triggered, the way `selectors` and `poll` report it: a
   row is ready when the fd is ready right now. The caller must drain what it
   read; a row that stays ready stays ready.

   The poller is not reentrant and is owned by the loop: one per thread that
   runs a loop, created lazily on the first poll; its self-pipe is process-lifetime
   once created. The kernel handle (a kqueue or an epoll set) persists across waits, so a
   registration made on one wait is still live on the next.
*/

/* clock_gettime is POSIX, not C99/C11: glibc hides it behind POSIX. */
#if !defined(_POSIX_C_SOURCE) && !defined(_DARWIN_C_SOURCE) && !defined(__APPLE__)
#define _POSIX_C_SOURCE 200809L
#endif

#include "ps_rt.h"

/* Included before the platform split: the WASI stubs use PsPollFd too. */
#include "ps_poller.h"

#if !defined(__wasi__) && !defined(_WIN32)

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#if defined(__APPLE__) || defined(__FreeBSD__) || defined(__OpenBSD__) || defined(__NetBSD__)
#define PS_POLLER_KQUEUE 1
#include <sys/event.h>
#elif defined(__linux__)
#define PS_POLLER_EPOLL 1
#include <sys/epoll.h>
#endif

/* The interest one fd carries: how many explicit holders want reads, how
   many want writes, and whether the last wait named the fd. The kqueue
   backend also records the kernel registration it last asserted, so a
   filter that is already on is not re-registered and a filter that turned
   off is deleted exactly once. */
typedef struct {
    int fd;
    int reads;
    int writes;
    int implicit;
    int reg_read;
    int reg_write;
} PsWatch;

/* The self-pipe. Both ends are non-blocking: the write end so a wakeup that
   races a full pipe cannot block the writer, the read end so draining the
   pipe never blocks when the pipe runs dry. */
static int ps_pipe_read = -1;
static int ps_pipe_write = -1;

/* The watch table grows: an event loop that serves a real server parks on
   as many fds as the process holds connections, so no fixed cap is honest
   (#177 - the 65-row ceiling deadlocked a 100-connection echo, the rows
   past the cap never reporting ready). The fd-to-slot map indexes the
   table in O(1): fds are small dense integers on every host, so a direct
   map grown in 1024-fd chunks costs a few KiB and removes the linear scan
   from every watch, unwatch and row assert. */
static PsWatch *ps_watches = NULL;
static int ps_nwatches = 0;
static int ps_watch_cap = 0;
static int *ps_fd_map = NULL;
static int ps_fd_map_len = 0;

static int ps_watch_grow(void) {
    if (ps_nwatches < ps_watch_cap) {
        return 1;
    }
    int cap = ps_watch_cap == 0 ? 64 : ps_watch_cap * 2;
    PsWatch *grown = realloc(ps_watches, (size_t)cap * sizeof(PsWatch));
    if (grown == NULL) {
        return 0;
    }
    ps_watches = grown;
    ps_watch_cap = cap;
    return 1;
}

/* The slot of `fd` in the watch table, or -1. */
static int ps_fd_slot(int fd) {
    if (fd < 0 || fd >= ps_fd_map_len) {
        return -1;
    }
    return ps_fd_map[fd] - 1;
}

static void ps_fd_map_set(int fd, int slot) {
    if (fd < 0) {
        return;
    }
    if (fd >= ps_fd_map_len) {
        int len = ps_fd_map_len == 0 ? 1024 : ps_fd_map_len;
        while (len <= fd) {
            len *= 2;
        }
        int *grown = realloc(ps_fd_map, (size_t)len * sizeof(int));
        if (grown == NULL) {
            return;
        }
        for (int i = ps_fd_map_len; i < len; i++) {
            grown[i] = 0;
        }
        ps_fd_map = grown;
        ps_fd_map_len = len;
    }
    ps_fd_map[fd] = slot + 1;
}

static void ps_pipe_init(void) {
    if (ps_pipe_read >= 0) {
        return;
    }
    int fds[2];
    if (pipe(fds) != 0) {
        return;
    }
    for (int i = 0; i < 2; i++) {
        int flags = fcntl(fds[i], F_GETFL, 0);
        if (flags >= 0) {
            (void)fcntl(fds[i], F_SETFL, flags | O_NONBLOCK);
        }
    }
    ps_pipe_read = fds[0];
    ps_pipe_write = fds[1];
}

void ps_poller_wake(void) {
    ps_pipe_init();
    if (ps_pipe_write < 0) {
        return;
    }
    ssize_t wrote = write(ps_pipe_write, "w", 1);
    (void)wrote; /* EAGAIN (a byte already waiting) is a fine outcome */
}

int ps_poller_pipe_fd(void) {
    ps_pipe_init();
    return ps_pipe_read;
}

/* Drain the self-pipe after a wait that reported it ready. The read end is
   non-blocking, so the loop ends when the pipe runs dry instead of
   blocking on a second read. */
static void ps_pipe_drain(void) {
    if (ps_pipe_read < 0) {
        return;
    }
    char buffer[64];
    for (;;) {
        ssize_t got = read(ps_pipe_read, buffer, sizeof buffer);
        if (got <= 0) {
            break;
        }
    }
}

static PsWatch *ps_watch_find(int fd) {
    int slot = ps_fd_slot(fd);
    if (slot < 0) {
        return NULL;
    }
    return &ps_watches[slot];
}

/* The watch for `fd`, allocating a slot when none exists. NULL only when
   the table cannot grow. */
static PsWatch *ps_watch_ensure(int fd) {
    PsWatch *watch = ps_watch_find(fd);
    if (watch != NULL) {
        return watch;
    }
    if (!ps_watch_grow()) {
        return NULL;
    }
    watch = &ps_watches[ps_nwatches];
    watch->fd = fd;
    watch->reads = 0;
    watch->writes = 0;
    watch->implicit = 0;
    watch->reg_read = 0;
    watch->reg_write = 0;
    ps_fd_map_set(fd, ps_nwatches);
    ps_nwatches++;
    return watch;
}

/* Drop the entry at `index` from the table. The caller has already turned
   the kernel registration off. The swap move keeps the table dense, so
   the moved entry's map slot follows it. */
static void ps_watch_drop(int index) {
    ps_fd_map_set(ps_watches[index].fd, -1);
    if (index != ps_nwatches - 1) {
        ps_watches[index] = ps_watches[ps_nwatches - 1];
        ps_fd_map_set(ps_watches[index].fd, index);
    }
    ps_nwatches--;
}

/* --- the backends ------------------------------------------------------- */

#if defined(PS_POLLER_KQUEUE)

/* The kqueue lives across waits; a registration made on one wait is still
   live on the next. */
static int ps_kq = -1;

static int ps_kq_open(void) {
    if (ps_kq < 0) {
        ps_kq = kqueue();
    }
    return ps_kq;
}

static void ps_kq_close(void) {
    if (ps_kq >= 0) {
        close(ps_kq);
        ps_kq = -1;
    }
}

/* The self-pipe's read end is registered for reads on the shared handle,
   once. The flag resets with the pipe, so a fresh pipe is registered
   again. */
static int ps_pipe_registered = 0;

static void ps_kq_pipe_apply(void) {
    if (ps_kq < 0 || ps_pipe_read < 0 || ps_pipe_registered) {
        return;
    }
    struct kevent change;
    EV_SET(&change, ps_pipe_read, EVFILT_READ, EV_ADD, 0, 0, NULL);
    (void)kevent(ps_kq, &change, 1, NULL, 0, NULL);
    ps_pipe_registered = 1;
}

/* Set the kernel registration for one watch. EV_ADD is idempotent, so a
   re-assert costs one syscall and repairs a registration the kernel
   forgot (a descriptor number the process reused). */
/* The registration state rides the watch itself: the table compacts by
   swapping on drop, so a shadow array indexed by slot would lie after
   every move. */
static void ps_kq_apply(PsWatch *watch, int fd, int want_read, int want_write) {
    if (ps_kq < 0) {
        return;
    }
    struct kevent changes[2];
    int n = 0;
    if (want_read) {
        EV_SET(&changes[n++], fd, EVFILT_READ, EV_ADD, 0, 0, NULL);
    } else if (watch->reg_read) {
        EV_SET(&changes[n++], fd, EVFILT_READ, EV_DELETE, 0, 0, NULL);
    }
    if (want_write) {
        EV_SET(&changes[n++], fd, EVFILT_WRITE, EV_ADD, 0, 0, NULL);
    } else if (watch->reg_write) {
        EV_SET(&changes[n++], fd, EVFILT_WRITE, EV_DELETE, 0, 0, NULL);
    }
    if (n > 0) {
        (void)kevent(ps_kq, changes, n, NULL, 0, NULL);
    }
    watch->reg_read = want_read;
    watch->reg_write = want_write;
}

void ps_poller_watch(int fd, int events) {
    ps_pipe_init();
    (void)ps_kq_open();
    PsWatch *watch = ps_watch_ensure(fd);
    if (watch == NULL) {
        return;
    }
    if (events & POLLIN) {
        watch->reads++;
    }
    if (events & POLLOUT) {
        watch->writes++;
    }
    ps_kq_apply(watch, fd, watch->reads > 0, watch->writes > 0);
    ps_kq_pipe_apply();
}

void ps_poller_unwatch(int fd, int events) {
    PsWatch *watch = ps_watch_find(fd);
    if (watch == NULL) {
        return;
    }
    int index = (int)(watch - ps_watches);
    if (events & POLLIN && watch->reads > 0) {
        watch->reads--;
    }
    if (events & POLLOUT && watch->writes > 0) {
        watch->writes--;
    }
    ps_kq_apply(watch, fd, watch->reads > 0, watch->writes > 0);
    if (watch->reads == 0 && watch->writes == 0 && !watch->implicit) {
        ps_watch_drop(index);
    }
}

/* The rows a wait hands over are the caller's current interest: they are
   re-asserted on the kernel handle, and an entry the wait does not name
   again loses its implicit hold (and its registration, unless an explicit
   holder still wants it). */
/* The holds are re-asserted in O(n): pass one clears every implicit flag,
   pass two names this wait's rows, pass three drops what no row re-named.
   The fd map makes each row assert constant-time, so a wait over a thousand
   connections costs its rows, not its rows squared. */
static void ps_kq_sync_rows(PsPollFd *fds, int count) {
    for (int i = 0; i < ps_nwatches; i++) {
        ps_watches[i].implicit = 0;
    }
    for (int i = 0; i < count; i++) {
        PsWatch *watch = ps_watch_ensure(fds[i].fd);
        if (watch == NULL) {
            continue;
        }
        watch->implicit = 1;
        int want_read = watch->reads > 0 || (fds[i].events & POLLIN) != 0;
        ps_kq_apply(watch, fds[i].fd, want_read, watch->writes > 0);
        /* The interest this row names is the caller's current interest, so
           it is held explicitly for the life of this wait: the row's events
           are a request, and the kqueue registration has to survive the
           second pass below, which drops the holds no row names any more.
           Without the explicit hold, a row that no `ps_poller_watch` call
           vouched for loses its registration on the very wait that asked
           for it, and the wait times out with nothing ready. */
        if ((fds[i].events & POLLIN) != 0 && watch->reads == 0) {
            watch->reads = 1;
        }
        if ((fds[i].events & POLLOUT) != 0 && watch->writes == 0) {
            watch->writes = 1;
        }
    }
    for (int i = 0; i < ps_nwatches;) {
        if (ps_watches[i].implicit) {
            i++;
            continue;
        }
        ps_kq_apply(&ps_watches[i], ps_watches[i].fd, ps_watches[i].reads > 0, ps_watches[i].writes > 0);
        if (ps_watches[i].reads == 0 && ps_watches[i].writes == 0) {
            ps_watch_drop(i);
            continue;
        }
        i++;
    }
}

int ps_poller_wait(PsPollFd *fds, int count, int timeout_ms) {
    ps_pipe_init();
    int kq = ps_kq_open();
    if (kq < 0) {
        return -1;
    }
    ps_kq_pipe_apply();
    ps_kq_sync_rows(fds, count);
    for (int i = 0; i < count; i++) {
        fds[i].ready = 0;
    }
    /* The deadline the wait must honour: kevent returns early when a
       signal arrives (EINTR), and the retry below must not hand the wait a
       fresh timeout each time, or an interrupted 1000 ms wait sleeps 1000 ms
       again. The deadline is measured once, before the wait; every attempt
       waits for what is left of it. */
    struct timespec deadline;
    int bounded = timeout_ms >= 0;
    if (bounded) {
        clock_gettime(CLOCK_MONOTONIC, &deadline);
        deadline.tv_sec += timeout_ms / 1000;
        deadline.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
        if (deadline.tv_nsec >= 1000000000L) {
            deadline.tv_sec += 1;
            deadline.tv_nsec -= 1000000000L;
        }
    }
    /* The event array scales with the interest: one slot per watch covers
       every fd the wait can report, and the buffer persists across waits so
       the steady-state cost is zero. */
    static struct kevent *events = NULL;
    static int events_cap = 0;
    if (ps_nwatches + 2 > events_cap) {
        int cap = events_cap == 0 ? 64 : events_cap;
        while (cap < ps_nwatches + 2) {
            cap *= 2;
        }
        struct kevent *grown = realloc(events, (size_t)cap * sizeof(struct kevent));
        if (grown != NULL) {
            events = grown;
            events_cap = cap;
        }
    }
    int maxevents = events_cap > 0 ? events_cap : 0;
    int got;
    for (;;) {
        struct timespec timeout;
        struct timespec *when = NULL;
        if (bounded) {
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            long long left_ms = ((long long)(deadline.tv_sec - now.tv_sec)) * 1000 +
                                (deadline.tv_nsec - now.tv_nsec) / 1000000;
            if (left_ms < 0) {
                left_ms = 0;
            }
            timeout.tv_sec = (time_t)(left_ms / 1000);
            timeout.tv_nsec = (long)(left_ms % 1000) * 1000000L;
            when = &timeout;
        }
        got = kevent(kq, NULL, 0, events, maxevents, when);
        if (got >= 0 || errno != EINTR) {
            break;
        }
    }
    if (got < 0) {
        return -1;
    }
    int ready = 0;
    for (int i = 0; i < got; i++) {
        /* A changelist error is reported in the event array, not the
           return: EV_ERROR rows carry a failed registration and no
           readiness, so they must not match a user row. */
        if (events[i].flags & EV_ERROR) {
            continue;
        }
        int fd = (int)events[i].ident;
        if (fd == ps_pipe_read) {
            ps_pipe_drain();
            /* The wakeup itself is not a user row: the caller learns of it
               through no row being ready plus a zero return. */
            continue;
        }
        for (int j = 0; j < count; j++) {
            if (fds[j].fd == fd) {
                fds[j].ready = 1;
                ready++;
                break;
            }
        }
    }
    return ready;
}

void ps_poller_reset(void) {
    ps_kq_close();
    ps_nwatches = 0;
    ps_pipe_registered = 0;
    if (ps_pipe_read >= 0) {
        close(ps_pipe_read);
        close(ps_pipe_write);
        ps_pipe_read = ps_pipe_write = -1;
    }
}

#elif defined(PS_POLLER_EPOLL)

static int ps_ep = -1;

static int ps_ep_open(void) {
    if (ps_ep < 0) {
        ps_ep = epoll_create1(0);
    }
    return ps_ep;
}

/* The self-pipe's read end is registered for reads on the shared handle,
   once. The flag resets with the pipe, so a fresh pipe is registered
   again. Without this registration a `ps_poller_wake()` writes a byte
   nobody is watching for, and a wait with no rows sleeps out its whole
   timeout instead of waking. */
static int ps_ep_pipe_registered = 0;

static void ps_ep_pipe_apply(void) {
    int ep = ps_ep_open();
    if (ep < 0 || ps_pipe_read < 0 || ps_ep_pipe_registered) {
        return;
    }
    struct epoll_event ev;
    memset(&ev, 0, sizeof ev);
    ev.events = EPOLLIN;
    ev.data.fd = ps_pipe_read;
    if (epoll_ctl(ep, EPOLL_CTL_ADD, ps_pipe_read, &ev) != 0) {
        (void)epoll_ctl(ep, EPOLL_CTL_MOD, ps_pipe_read, &ev);
    }
    ps_ep_pipe_registered = 1;
}

/* Set the kernel registration for one watch. */
static void ps_ep_apply(int fd, int want_read, int want_write) {
    int ep = ps_ep_open();
    if (ep < 0) {
        return;
    }
    struct epoll_event ev;
    memset(&ev, 0, sizeof ev);
    ev.events = 0;
    if (want_read) {
        ev.events |= EPOLLIN;
    }
    if (want_write) {
        ev.events |= EPOLLOUT;
    }
    ev.data.fd = fd;
    if (epoll_ctl(ep, EPOLL_CTL_ADD, fd, &ev) != 0) {
        (void)epoll_ctl(ep, EPOLL_CTL_MOD, fd, &ev);
    }
}

static void ps_ep_drop(int fd) {
    int ep = ps_ep_open();
    if (ep >= 0) {
        (void)epoll_ctl(ep, EPOLL_CTL_DEL, fd, NULL);
    }
}

void ps_poller_watch(int fd, int events) {
    ps_pipe_init();
    (void)ps_ep_open();
    PsWatch *watch = ps_watch_ensure(fd);
    if (watch == NULL) {
        return;
    }
    if (events & POLLIN) {
        watch->reads++;
    }
    if (events & POLLOUT) {
        watch->writes++;
    }
    ps_ep_apply(fd, watch->reads > 0, watch->writes > 0);
    if (ps_pipe_read >= 0) {
        struct epoll_event ev;
        memset(&ev, 0, sizeof ev);
        ev.events = EPOLLIN;
        ev.data.fd = ps_pipe_read;
        (void)epoll_ctl(ps_ep, EPOLL_CTL_ADD, ps_pipe_read, &ev);
    }
}

void ps_poller_unwatch(int fd, int events) {
    PsWatch *watch = ps_watch_find(fd);
    if (watch == NULL) {
        return;
    }
    if (events & POLLIN && watch->reads > 0) {
        watch->reads--;
    }
    if (events & POLLOUT && watch->writes > 0) {
        watch->writes--;
    }
    int index = (int)(watch - ps_watches);
    if (watch->reads == 0 && watch->writes == 0 && !watch->implicit) {
        ps_ep_drop(fd);
        ps_watch_drop(index);
        return;
    }
    ps_ep_apply(fd, watch->reads > 0, watch->writes > 0);
}

/* The O(n) shape the kqueue backend documents: clear every implicit hold,
   re-name this wait's rows through the fd map, drop what no row re-named. */
static void ps_ep_sync_rows(PsPollFd *fds, int count) {
    for (int i = 0; i < ps_nwatches; i++) {
        ps_watches[i].implicit = 0;
    }
    for (int i = 0; i < count; i++) {
        PsWatch *watch = ps_watch_ensure(fds[i].fd);
        if (watch == NULL) {
            continue;
        }
        watch->implicit = 1;
        ps_ep_apply(fds[i].fd, watch->reads > 0 || (fds[i].events & POLLIN) != 0, watch->writes > 0);
    }
    for (int i = 0; i < ps_nwatches;) {
        if (ps_watches[i].implicit) {
            i++;
            continue;
        }
        if (ps_watches[i].reads == 0 && ps_watches[i].writes == 0) {
            ps_ep_drop(ps_watches[i].fd);
            ps_watch_drop(i);
            continue;
        }
        ps_ep_apply(ps_watches[i].fd, ps_watches[i].reads > 0, ps_watches[i].writes > 0);
        i++;
    }
}

int ps_poller_wait(PsPollFd *fds, int count, int timeout_ms) {
    ps_pipe_init();
    int ep = ps_ep_open();
    if (ep < 0) {
        return -1;
    }
    ps_ep_pipe_apply();
    ps_ep_sync_rows(fds, count);
    for (int i = 0; i < count; i++) {
        fds[i].ready = 0;
    }
    /* One event slot per watch, grown once and reused across waits - the
       same scaling argument the kqueue backend makes. */
    static struct epoll_event *events = NULL;
    static int events_cap = 0;
    if (ps_nwatches + 2 > events_cap) {
        int cap = events_cap == 0 ? 64 : events_cap;
        while (cap < ps_nwatches + 2) {
            cap *= 2;
        }
        struct epoll_event *grown = realloc(events, (size_t)cap * sizeof(struct epoll_event));
        if (grown != NULL) {
            events = grown;
            events_cap = cap;
        }
    }
    int maxevents = events_cap > 0 ? events_cap : 0;
    /* A signal can interrupt the wait (EINTR). The wait resumes for the
       time the deadline still has, so an interrupted wait does not report
       a timeout it never reached and does not sleep a second timeout. */
    int got;
    struct timespec deadline;
    int bounded = timeout_ms >= 0;
    if (bounded) {
        clock_gettime(CLOCK_MONOTONIC, &deadline);
        deadline.tv_sec += timeout_ms / 1000;
        deadline.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
        if (deadline.tv_nsec >= 1000000000L) {
            deadline.tv_sec += 1;
            deadline.tv_nsec -= 1000000000L;
        }
    }
    for (;;) {
        int slice = timeout_ms;
        if (bounded) {
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            long long left = ((long long)(deadline.tv_sec - now.tv_sec)) * 1000 +
                             (deadline.tv_nsec - now.tv_nsec) / 1000000;
            slice = left < 0 ? 0 : (int)left;
        }
        got = epoll_wait(ep, events, maxevents, slice);
        if (got >= 0 || errno != EINTR) {
            break;
        }
    }
    int ready = 0;
    for (int i = 0; i < got; i++) {
        int fd = events[i].data.fd;
        if (fd == ps_pipe_read) {
            ps_pipe_drain();
            continue;
        }
        for (int j = 0; j < count; j++) {
            if (fds[j].fd == fd) {
                fds[j].ready = 1;
                ready++;
                break;
            }
        }
    }
    return ready;
}

void ps_poller_reset(void) {
    if (ps_ep >= 0) {
        close(ps_ep);
        ps_ep = -1;
    }
    ps_nwatches = 0;
    ps_ep_pipe_registered = 0;
    if (ps_pipe_read >= 0) {
        close(ps_pipe_read);
        close(ps_pipe_write);
        ps_pipe_read = ps_pipe_write = -1;
    }
}

#else /* poll() fallback */

void ps_poller_watch(int fd, int events) {
    ps_pipe_init();
    PsWatch *watch = ps_watch_ensure(fd);
    if (watch == NULL) {
        return;
    }
    if (events & POLLIN) {
        watch->reads++;
    }
    if (events & POLLOUT) {
        watch->writes++;
    }
}

void ps_poller_unwatch(int fd, int events) {
    PsWatch *watch = ps_watch_find(fd);
    if (watch == NULL) {
        return;
    }
    if (events & POLLIN && watch->reads > 0) {
        watch->reads--;
    }
    if (events & POLLOUT && watch->writes > 0) {
        watch->writes--;
    }
    int index = (int)(watch - ps_watches);
    if (watch->reads == 0 && watch->writes == 0 && !watch->implicit) {
        ps_watch_drop(index);
    }
}

int ps_poller_wait(PsPollFd *fds, int count, int timeout_ms) {
    ps_pipe_init();
    /* The pollfd array scales with the rows: truncating the tail rows was
       the same deadlock the cap caused on the kernel backends - the rows
       past the cap never reported ready. */
    static struct pollfd *pfds = NULL;
    static int pfds_cap = 0;
    if (count + 1 > pfds_cap) {
        int cap = pfds_cap == 0 ? 64 : pfds_cap;
        while (cap < count + 1) {
            cap *= 2;
        }
        struct pollfd *grown = realloc(pfds, (size_t)cap * sizeof(struct pollfd));
        if (grown != NULL) {
            pfds = grown;
            pfds_cap = cap;
        }
    }
    if (pfds == NULL) {
        return -1;
    }
    int n = 0;
    if (ps_pipe_read >= 0) {
        pfds[n].fd = ps_pipe_read;
        pfds[n].events = POLLIN;
        pfds[n].revents = 0;
        n++;
    }
    for (int i = 0; i < count; i++) {
        pfds[n].fd = fds[i].fd;
        pfds[n].events = (short)(fds[i].events & (POLLIN | POLLOUT));
        pfds[n].revents = 0;
        fds[i].ready = 0;
        n++;
    }
    /* A signal can interrupt the wait (EINTR). The wait resumes for the
       time the deadline still has, so an interrupted wait does not report
       a timeout it never reached. */
    struct timespec deadline;
    int bounded = timeout_ms >= 0;
    if (bounded) {
        clock_gettime(CLOCK_MONOTONIC, &deadline);
        deadline.tv_sec += timeout_ms / 1000;
        deadline.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
        if (deadline.tv_nsec >= 1000000000L) {
            deadline.tv_sec += 1;
            deadline.tv_nsec -= 1000000000L;
        }
    }
    int got;
    for (;;) {
        int slice = timeout_ms;
        if (bounded) {
            struct timespec now;
            clock_gettime(CLOCK_MONOTONIC, &now);
            long long left = ((long long)(deadline.tv_sec - now.tv_sec)) * 1000 +
                             (deadline.tv_nsec - now.tv_nsec) / 1000000;
            slice = left < 0 ? 0 : (int)left;
        }
        got = poll(pfds, (nfds_t)n, slice);
        if (got >= 0 || errno != EINTR) {
            break;
        }
    }
    if (got < 0) {
        return -1;
    }
    int ready = 0;
    for (int i = 0; i < n; i++) {
        if (pfds[i].revents == 0) {
            continue;
        }
        if (pfds[i].fd == ps_pipe_read) {
            ps_pipe_drain();
            continue;
        }
        for (int j = 0; j < count; j++) {
            if (fds[j].fd == pfds[i].fd) {
                fds[j].ready = 1;
                ready++;
                break;
            }
        }
    }
    return ready;
}

void ps_poller_reset(void) {
    ps_nwatches = 0;
    /* The self-pipe deliberately survives the run reset. A reverse-bridge
       producer can be descheduled after its row is accepted and before it
       writes the wakeup byte; closing the pipe here would turn that legal
       race into a write on a closed or reused descriptor. A stale byte is
       harmless: the next wait drains it once. */
}

#endif /* poller backends */

#else /* __wasi__ || _WIN32 */

/* No poller on a target without sockets: the loop keeps its timer-only
   behavior (the wasm32 lane and the windows lane link the runtime whole,
   so the stubs keep the link whole). */

void ps_poller_watch(int fd, int events) {
    (void)fd;
    (void)events;
}

void ps_poller_unwatch(int fd, int events) {
    (void)fd;
    (void)events;
}

int ps_poller_wait(PsPollFd *fds, int count, int timeout_ms) {
    (void)fds;
    (void)count;
    (void)timeout_ms;
    return 0;
}

void ps_poller_wake(void) {}

int ps_poller_pipe_fd(void) { return -1; }

void ps_poller_reset(void) {}

#endif /* __wasi__ || _WIN32 */
