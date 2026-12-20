/* SPDX-License-Identifier: Apache-2.0 */

/* pyscriptc runtime — the small-object allocator (stage 1 of #2337).
 *
 * A port of scriptc's scr_alloc.c core, per the approved design
 * (docs/superpowers/plans/arc-port-design.md section 3): same class table,
 * same chunk geometry, same ownership tagging. The port diverges from the
 * reference where pyscriptc's object model allows, each by design:
 *
 * - No 32-bit reference constraint: scriptc keeps large blocks in the
 *   window so object fields stay below 32 GiB; pyscriptc references are
 *   full pointers, so blocks above 512 bytes are the system allocator's.
 * - No THP, prefault helper, core-dump management, huge-page classes or
 *   trim machinery: those are tuning for long-running worker executables.
 *   Pages commit on first touch; the window costs address space only.
 * - No slice geometry: the slices exist so emitted inline fast paths can
 *   test ownership without the chunk map. pyscriptc emits no inlined fast
 *   paths yet (the layout is fixed for when it does); the chunk map alone
 *   answers ownership.
 * - Thread exit leaks the arena's chunks in v1: the arena-of-exited-
 *   thread return path is worker machinery. A thread's live objects stay
 *   valid (they are never freed in stage 1 regardless); only its free
 *   blocks strand. Documented, revisited with the ARC lanes.
 *
 * Correctness invariants that must NOT diverge, because stage 2 builds on
 * them: every small block comes from the window; a free can tell in O(1)
 * whether the block is the freeing thread's own (inline fast path) or not
 * (slow path); same-thread alloc/free of same-class blocks is atomic-free;
 * remote frees are a lock-free inbox the owner drains on refill.
 *
 * Stage 1 discipline: objects are never freed (counts are written, never
 * decremented — the rc word lands in the object-layout pass). The free
 * path IS exercised: transient runtime buffers allocate through ps_alloc
 * and release through ps_free exactly as they did through calloc/free.
 */
#include "ps_rt.h"

#include <stdlib.h>
#include <limits.h>
#include <string.h>

/* The window reservation needs POSIX mmap semantics. Windows and WASI
 * keep the system-malloc fallback for the whole allocator in v1 — every
 * entry point passes through, exactly as the design's fallback clause
 * specifies. (Windows gets the window when the contract proves itself on
 * POSIX; the chunk-table ownership scheme ports onto VirtualAlloc with
 * the same geometry, and the fallback keeps every correct program
 * correct meanwhile.) */
#if defined(_WIN32) || defined(__wasi__) || defined(__wasm__)
#define PS_SA_SUPPORTED 0
#else
#define PS_SA_SUPPORTED 1
#endif

#if PS_SA_SUPPORTED
#include <pthread.h>
#include <sched.h>
#include <sys/mman.h>
#include <unistd.h>
#include <time.h>
#endif

#if PS_SA_SUPPORTED

/* ── size classes ───────────────────────────────────────────────────────
 * The reference table verbatim: requests up to 128 bytes take a class per
 * 8-byte step, larger ones a class per 16-byte step up to 512. The class
 * of 49-56 byte requests holds 64-byte blocks rather than straddling cache
 * lines. Chunks start page-aligned, so a class whose block size is a
 * multiple of 16 keeps its blocks 16-byte aligned. */
#define PS_SA_FINE_MAX 128u
#define PS_SA_WIDE 6u
#define PS_SA_NCLASS 40u
#define PS_SA_MAX 512u

static inline unsigned ps_sa_class(size_t n) {
    unsigned k = (unsigned)((n - 1) >> 3);
    return k < PS_SA_FINE_MAX / 8 ? k : (k + PS_SA_FINE_MAX / 8) >> 1;
}

static inline size_t ps_sa_class_size(unsigned c) {
    if (c < PS_SA_FINE_MAX / 8) {
        return (size_t)(c + 1 + (c == PS_SA_WIDE)) * 8;
    }
    return (size_t)(c + 1 - PS_SA_FINE_MAX / 16) * 16;
}

typedef struct PsSaBlock {
    struct PsSaBlock *next;
} PsSaBlock;

/* ── the window ─────────────────────────────────────────────────────────
 * One process-wide reservation handed out in 4 MiB chunks. The chunk table
 * records each chunk's owner as (tag << 0) | class in one uint16 — the
 * tag in the high byte, the class in the low — or 0 for a chunk that holds
 * no small blocks. A block p of the calling thread's arena is one whose
 * entry xors with the thread's tag to below 256. The chunk map repeats the
 * entries indexed by absolute address over the first 32 GiB, so the test
 * needs neither the window base nor a bounds check. */
#define PS_SA_CHUNK_SHIFT 22u
#define PS_SA_CHUNK ((size_t)1 << PS_SA_CHUNK_SHIFT)
#define PS_SA_WINDOW_CHUNKS 7168u
#define PS_SA_MAP_CHUNKS 8192u

static uint16_t ps_sa_chunks[PS_SA_WINDOW_CHUNKS];
static uint16_t ps_sa_chunk_map[PS_SA_MAP_CHUNKS];
static size_t ps_sa_map_first = SIZE_MAX;

static char *ps_sa_window;
static size_t ps_sa_window_chunks;
static size_t ps_sa_window_top;
static int ps_sa_window_refused;
static char ps_sa_window_lock;

static void ps_sa_spin_take(char *lock) {
    while (__atomic_test_and_set(lock, __ATOMIC_ACQUIRE)) {
        sched_yield();
    }
}

static void ps_sa_window_lock_take(void) {
    ps_sa_spin_take(&ps_sa_window_lock);
}

static void ps_sa_window_lock_drop(void) {
    __atomic_clear(&ps_sa_window_lock, __ATOMIC_RELEASE);
}

static inline void ps_sa_chunk_set(size_t i, uint16_t v) {
    __atomic_store_n(&ps_sa_chunks[i], v, __ATOMIC_RELAXED);
    if (ps_sa_map_first != SIZE_MAX) {
        __atomic_store_n(&ps_sa_chunk_map[ps_sa_map_first + i], v, __ATOMIC_RELAXED);
    }
}

static void *ps_sa_map(size_t span) {
    int flags = MAP_PRIVATE | MAP_ANON;
#ifdef MAP_NORESERVE
    flags |= MAP_NORESERVE;
#endif
    void *p = mmap(NULL, span, PROT_READ | PROT_WRITE, flags, -1, 0);
    return p == MAP_FAILED ? NULL : p;
}

/* Reserves the window once, anywhere the system puts it: pages commit on
 * first touch, so the reservation itself costs address space only. A host
 * that refuses the whole window gets a smaller one, down to 1 GiB; an
 * exhausted or refused window leaves small blocks to the system allocator. */
/* The window slides within [4 GiB, 32 GiB): the fixed low range keeps
 * the chunk map indexed by absolute address over exactly the first 32 GiB
 * (so the ownership test needs neither the window base nor a bounds
 * check), keeps every window block inside the range the sanitizers
 * shadow (an unrestricted mmap lands high on a TSan binary, which is a
 * hard incompatibility — ThreadSanitizer: unexpected memory mapping),
 * and leaves the C library's own arena the room it expects. The start
 * randomizes by whole chunks off the entropy getentropy offers, so a
 * binary does not pin its layout. The reservation itself costs nothing:
 * MAP_FIXED_NOREPLACE over an empty range, pages commit on first touch. */
#define PS_SA_WINDOW_LOW ((uintptr_t)4 << 30)
#define PS_SA_WINDOW_HIGH ((uintptr_t)32 << 30)

#ifdef __linux__
static char *ps_sa_map_fixed(uintptr_t at, size_t span) {
    int flags = MAP_PRIVATE | MAP_ANON;
#ifdef MAP_NORESERVE
    flags |= MAP_NORESERVE;
#endif
#ifdef MAP_FIXED_NOREPLACE
    flags |= MAP_FIXED_NOREPLACE;
#else
    /* Pre-4.17 kernels: MAP_FIXED would clobber an occupied range, so a
     * host this old gets no window at all rather than a dangerous one. */
    return NULL;
    (void)at;
    (void)span;
#endif
    void *p = mmap((void *)at, span, PROT_READ | PROT_WRITE, flags, -1, 0);
    return p == MAP_FAILED ? NULL : (char *)p;
}
#endif

static int ps_sa_window_reserve(void) {
    if (__atomic_load_n(&ps_sa_window, __ATOMIC_ACQUIRE)) {
        return 1;
    }
    ps_sa_window_lock_take();
    if (!ps_sa_window && !ps_sa_window_refused) {
        char *p = NULL;
        size_t want = (size_t)PS_SA_WINDOW_CHUNKS << PS_SA_CHUNK_SHIFT;
        size_t min = (size_t)1 << 30;
        size_t size = want;
        uintptr_t base = PS_SA_WINDOW_LOW;
        for (;;) {
#ifndef __linux__
            /* macOS and the other POSIX targets: no exact-placement mmap
             * primitive without clobber risk, so the window goes wherever
             * the system puts it — correct through the chunk-table lookup
             * regardless, only the first-32-GiB map optimization may not
             * apply. TSan shadow constraints are a linux concern. */
            if ((p = ps_sa_map(size))) {
                break;
            }
            size /= 2;
            if (size < min) {
                break;
            }
            continue;
#endif
            /* A slide candidate within the low range, whole chunks. */
            uintptr_t room = PS_SA_WINDOW_HIGH - PS_SA_WINDOW_LOW - size;
            uintptr_t slide = 0;
            if (room) {
                uintptr_t slide_chunks = room >> PS_SA_CHUNK_SHIFT;
                uintptr_t r = 0;
#ifdef __linux__
                struct timespec ts;
                clock_gettime(CLOCK_MONOTONIC, &ts);
                r = (uintptr_t)ts.tv_nsec ^ ((uintptr_t)ts.tv_sec << 20) ^ (uintptr_t)&r;
#else
                r = (uintptr_t)&r;
#endif
                if (slide_chunks) {
                    slide = (uintptr_t)(r % (slide_chunks + 1)) << PS_SA_CHUNK_SHIFT;
                }
            }
#ifdef __linux__
            if ((p = ps_sa_map_fixed(base + slide, size))) {
                break;
            }
#endif
            /* The candidate was occupied: slide forward a chunk at a time,
             * halve the window at the range end. */
            base += PS_SA_CHUNK;
            if (base + size > PS_SA_WINDOW_HIGH) {
                base = PS_SA_WINDOW_LOW;
                size /= 2;
                if (size < min) {
                    break;
                }
            }
        }
        if (p && size >= min) {
            ps_sa_window_chunks = size >> PS_SA_CHUNK_SHIFT;
            if ((uintptr_t)p + size <= (uintptr_t)PS_SA_MAP_CHUNKS << PS_SA_CHUNK_SHIFT) {
                ps_sa_map_first = (uintptr_t)p >> PS_SA_CHUNK_SHIFT;
            }
            __atomic_store_n(&ps_sa_window, p, __ATOMIC_RELEASE);
        } else {
            ps_sa_window_refused = 1;
        }
    }
    ps_sa_window_lock_drop();
    return __atomic_load_n(&ps_sa_window, __ATOMIC_ACQUIRE) != NULL;
}

/* Takes one chunk for `owner` from the window's top with one atomic add;
 * NULL when the window has no room left. */
static char *ps_sa_chunk_take(uint16_t owner) {
    char *w = __atomic_load_n(&ps_sa_window, __ATOMIC_ACQUIRE);
    if (!w) {
        return NULL;
    }
    size_t i = __atomic_fetch_add(&ps_sa_window_top, 1, __ATOMIC_RELAXED);
    if (i >= ps_sa_window_chunks) {
        return NULL;
    }
    ps_sa_chunk_set(i, owner);
    return w + (i << PS_SA_CHUNK_SHIFT);
}

/* ── per-thread arenas ──────────────────────────────────────────────────
 * Each thread carves its size classes from chunks of its own, so the
 * common case — object allocated, used and freed on one thread — never
 * touches an atomic anywhere in the system. The arena registers a tag at
 * first use; the tag names the arena in the chunk table and indexes the
 * remote-free inbox registry. */
#define PS_SA_MAX_ARENAS 128u
#define PS_SA_TAG_NONE 0x7f00u

typedef struct PsSaState {
    uint64_t tag; /* (index + 1) << 8 while registered */
    PsSaBlock *free[PS_SA_NCLASS];
    char *bump[PS_SA_NCLASS], *lim[PS_SA_NCLASS];
} PsSaState;

static _Thread_local PsSaState ps_sa = {.tag = PS_SA_TAG_NONE};

/* The remote-free inboxes, one per registered arena: a lock-free Treiber
 * stack of blocks other threads freed. The owner drains its inbox into its
 * class free lists on refill, where it already walks slow. */
typedef struct PsSaRemote {
    PsSaBlock *volatile head;
} PsSaRemote;

static PsSaRemote ps_sa_remotes[PS_SA_MAX_ARENAS];
static volatile unsigned ps_sa_arena_count;
static _Thread_local unsigned ps_sa_arena_index = UINT_MAX;

static unsigned ps_sa_register(void) {
    if (ps_sa_arena_index != UINT_MAX) {
        return ps_sa_arena_index;
    }
    unsigned i = __atomic_fetch_add(&ps_sa_arena_count, 1, __ATOMIC_ACQ_REL);
    if (i >= PS_SA_MAX_ARENAS) {
        /* More threads than arenas: the arena stays unregistered, the tag
         * matches nothing, and every alloc falls to the slow path, which
         * uses the system allocator. Correct, only slower. */
        ps_sa_arena_index = UINT_MAX - 1;
        return ps_sa_arena_index;
    }
    ps_sa_arena_index = i;
    ps_sa.tag = (uint64_t)(i + 1) << 8;
    return i;
}

/* ── allocation ─────────────────────────────────────────────────────────*/

/* Carves one block of class c from the bump frontier, or NULL when the
 * chunk is full. The frontier is zeroed pages on first touch, so a fresh
 * carve needs no memset — the reuse path zeroes instead. */
static inline void *ps_sa_carve(unsigned c, size_t sz) {
    char *p = ps_sa.bump[c];
    if (p == NULL) {
        return NULL;
    }
    char *next = p + sz;
    if (next > ps_sa.lim[c]) {
        return NULL;
    }
    ps_sa.bump[c] = next;
    return p;
}

static void *ps_sa_refill(unsigned c, size_t sz);

/* The fast path, out-of-line in the runtime for now: free-list pop, then
 * bump carve, then the slow refill. The layout of PsSaState is fixed so a
 * later backend can inline exactly this against the thread-hot state. */
static inline void *ps_sa_alloc_small(size_t n, int zeroed) {
    unsigned c = ps_sa_class(n);
    size_t sz = ps_sa_class_size(c);
    PsSaBlock *head = ps_sa.free[c];
    if (head) {
        ps_sa.free[c] = head->next;
        if (zeroed) {
            memset(head, 0, sz);
        }
        return head;
    }
    void *p = ps_sa_carve(c, sz);
    if (p) {
        return p;
    }
    return ps_sa_refill(c, sz);
}

/* A chunk's worth of blocks of sz bytes: the trailing fragment never fits
 * a block, and the carve frontier starts at the chunk base. */
static void *ps_sa_refill(unsigned c, size_t sz) {
    /* Drain the remote inbox first: blocks other threads freed become this
     * arena's again, class by class. Cheap because refills are rare. */
    unsigned idx = ps_sa_arena_index;
    if (idx < PS_SA_MAX_ARENAS) {
        PsSaBlock *inbox = __atomic_exchange_n(&ps_sa_remotes[idx].head, NULL, __ATOMIC_ACQUIRE);
        while (inbox) {
            PsSaBlock *next = inbox->next;
            /* The inbox chain is classless: each block's class comes from
             * its chunk-table entry. */
            size_t off = (size_t)((char *)inbox - ps_sa_window) >> PS_SA_CHUNK_SHIFT;
            unsigned bc = ps_sa_chunks[off] & 0xff;
            inbox->next = ps_sa.free[bc];
            ps_sa.free[bc] = inbox;
            inbox = next;
        }
        PsSaBlock *head = ps_sa.free[c];
        if (head) {
            ps_sa.free[c] = head->next;
            memset(head, 0, sz);
            return head;
        }
    }
    char *chunk = ps_sa_chunk_take((uint16_t)(ps_sa.tag | c));
    if (!chunk) {
        /* The window is exhausted or refused: small blocks fall to the
         * system allocator, and the free path tells them apart by the
         * chunk map (their entries are 0, xoring to no tag). */
        void *p = calloc(1, sz);
        if (!p) {
            abort();
        }
        return p;
    }
    size_t bytes = PS_SA_CHUNK / sz * sz;
    ps_sa.bump[c] = chunk + sz;
    ps_sa.lim[c] = chunk + bytes;
    return chunk;
}

/* ── free ───────────────────────────────────────────────────────────────*/

/* Whether p is a small block of the calling thread's arena: the chunk
 * map's entry xors with the thread's tag to below 256, and the low byte is
 * the class. */
static inline int ps_sa_own(const void *p, unsigned *class_out) {
    uintptr_t idx = (uintptr_t)p >> PS_SA_CHUNK_SHIFT;
    if (idx >= PS_SA_MAP_CHUNKS) {
        return 0;
    }
    unsigned entry = ps_sa_chunk_map[idx];
    unsigned x = entry ^ (unsigned)ps_sa.tag;
    if (x < 256) {
        *class_out = x;
        return 1;
    }
    return 0;
}

/* The arena index of the tag in a chunk-table entry, or UINT_MAX for the
 * empty tag. */
static inline unsigned ps_sa_entry_arena(unsigned entry) {
    unsigned t = entry & 0xff00u;
    if (!t || t == PS_SA_TAG_NONE) {
        return UINT_MAX;
    }
    return (t >> 8) - 1;
}

static void ps_sa_free_foreign(void *p, unsigned entry) {
    unsigned idx = ps_sa_entry_arena(entry);
    if (idx < PS_SA_MAX_ARENAS) {
        /* Lock-free push onto the owner's inbox. The owner drains on
         * refill; if the owner thread has exited, the blocks strand with
         * its arena (the v1 leak, documented). */
        PsSaRemote *r = &ps_sa_remotes[idx];
        PsSaBlock *head;
        do {
            head = (PsSaBlock *)r->head;
            ((PsSaBlock *)p)->next = head;
        } while (!__atomic_compare_exchange_n(&r->head, &head, (PsSaBlock *)p, 0, __ATOMIC_RELEASE, __ATOMIC_RELAXED));
        return;
    }
    /* A chunk-table entry of 0: not a small block at all — either a system
     * allocation or a chunk outside the map. System free is right for the
     * system case; a window block whose map entry is missing cannot occur
     * while the window lies in the map's range. */
    free(p);
}

/* The chunk-table entry of the chunk holding p, by the window base: the
 * fallback when the chunk map does not answer (the window mapped above
 * the map's range, or the address lies past it). 0 outside the window. */
static unsigned ps_sa_owner(const void *p) {
    char *w = __atomic_load_n(&ps_sa_window, __ATOMIC_ACQUIRE);
    if (!w) {
        return 0;
    }
    uintptr_t off = (uintptr_t)p - (uintptr_t)w;
    if (off >= (uintptr_t)ps_sa_window_chunks << PS_SA_CHUNK_SHIFT) {
        return 0;
    }
    return ps_sa_chunks[off >> PS_SA_CHUNK_SHIFT];
}

static inline void ps_sa_free_small(void *p) {
    unsigned c;
    if (ps_sa_own(p, &c)) {
        ((PsSaBlock *)p)->next = ps_sa.free[c];
        ps_sa.free[c] = (PsSaBlock *)p;
        return;
    }
    /* The map may be empty or miss: the table answers by the window base.
     * Another arena's block goes to its owner's inbox; a non-window block
     * (entry 0) is the system allocator's. */
    unsigned entry = ps_sa_owner(p);
    if (entry) {
        unsigned x = entry ^ (unsigned)ps_sa.tag;
        if (x < 256) {
            ((PsSaBlock *)p)->next = ps_sa.free[x];
            ps_sa.free[x] = (PsSaBlock *)p;
            return;
        }
    }
    ps_sa_free_foreign(p, entry);
}

#endif /* PS_SA_SUPPORTED */

/* ── entry points ───────────────────────────────────────────────────────
 * ps_alloc keeps its exact contract: zeroed memory, abort on failure.
 * Memory from ps_alloc must be freed with ps_free — never the system
 * free — and memory from the system malloc must never reach ps_free.
 * The runtime's transient callers follow the pair discipline. */
void *ps_alloc(int64_t n) {
    if (n < 1) {
        n = 1;
    }
#if PS_SA_SUPPORTED
    if ((size_t)n <= PS_SA_MAX && ps_sa_window_reserve()) {
        ps_sa_register();
        if (ps_sa_arena_index < PS_SA_MAX_ARENAS) {
            return ps_sa_alloc_small((size_t)n, 1);
        }
    }
#endif
    void *p = calloc(1, (size_t)n);
    if (!p) {
        abort();
    }
    return p;
}

void ps_free(void *p) {
    if (!p) {
        return;
    }
#if PS_SA_SUPPORTED
    ps_sa_free_small(p);
#else
    free(p);
#endif
}
