/* SPDX-License-Identifier: Apache-2.0 */

/* pyscriptc runtime - the refcount word (stage 1 of #2337).
 *
 * The contract of docs/superpowers/plans/arc-port-design.md section 1:
 * the first word of every heap object carries the count in bits 0-31,
 * the layout id in bits 32-61, the frozen bit at 62 and the program-
 * lifetime bit at 63. The count never reaches 2^32 - the immortal count
 * is all-ones - so count reads go through the masked accessor and never
 * test the raw word.
 *
 * Stage-1 discipline: constructors write the word; nothing decrements
 * and nothing reads it back yet. The accessors exist so stage 2's
 * insertion pass emits against a fixed contract.
 */
#ifndef PS_RC_H
#define PS_RC_H

#include <stdint.h>

/* The layout ids of the builtin types and runtime-internal fixed layouts,
 * fixed small numbers so the insertion pass can special-case the immortal
 * kinds without a table read. User classes count from the emitted-class
 * base the compiler assigns. */
enum {
    PS_LAYOUT_NONE = 0,
    PS_LAYOUT_STR = 1,
    PS_LAYOUT_INT = 2,
    PS_LAYOUT_FLOAT = 3,
    PS_LAYOUT_LIST = 4,
    PS_LAYOUT_DICT = 5,
    PS_LAYOUT_SET = 6,
    PS_LAYOUT_TUPLE = 7,
    PS_LAYOUT_BYTES = 8,
    PS_LAYOUT_BOOL = 9,
    PS_LAYOUT_ITER = 10,
    PS_LAYOUT_BYTEARRAY = 11,
    PS_LAYOUT_TUPLE_KEY = 12,
    PS_LAYOUT_UNION = 13,
    PS_LAYOUT_USER_BASE = 16
};

#define PS_RC_COUNT_MASK 0xFFFFFFFFull
#define PS_RC_FROZEN (1ull << 62)
#define PS_RC_PROGRAM (1ull << 63)
#define PS_RC_IMMORTAL (PS_RC_PROGRAM | PS_RC_COUNT_MASK)

/* Thread escalation of the stage-2 str pair. A program that never starts a
   thread keeps the owner-thread non-atomic fast path. The first thread
   start publishes this flag before the spawn edge; every later retain or
   release uses one atomic RMW, so backing shared across threads cannot
   lose a count. Biased refcounting replaces this conservative escalation
   with per-object owner fast paths in the generalized stage. */
extern int ps_rc_threads_live;
void ps_rc_note_thread(void);
static inline int ps_rc_threaded(void) {
    return __atomic_load_n(&ps_rc_threads_live, __ATOMIC_ACQUIRE) != 0;
}

/* The word of a fresh object: count 1, no bits, the kind's layout id. */
static inline uint64_t ps_rc_new(unsigned layout) {
    return 1 | ((uint64_t)layout << 32);
}

/* The word of an immortal: compile-time constants, interned strings and
 * the singletons carry the program-lifetime bit and the all-ones count,
 * so an incref/decref pair on one is a no-op by the first-instruction
 * test and the count never wraps. */
#include <stdlib.h>


static inline uint64_t ps_rc_immortal(unsigned layout) {
    return PS_RC_IMMORTAL | ((uint64_t)layout << 32);
}

/* Count reads mask the word: the immortal count reads as all-ones and
 * never reaches the zero test. */
static inline uint32_t ps_rc_count(uint64_t rc) {
    return (uint32_t)(rc & PS_RC_COUNT_MASK);
}

static inline unsigned ps_rc_layout(uint64_t rc) {
    return (unsigned)((rc >> 32) & 0x3FFFFFFFu);
}


/* The immortal test the incref/decref fast paths lead with: one bit
 * test, no atomic for the constants a program holds most. */
static inline int ps_rc_is_immortal(uint64_t rc) {
    /* The program bit marks the compile-time immortals. A count saturated
       at all-ones joins them dynamically: 2^32 net references to one
       object is adversarial, never organic, and pinning the object in the
       leak-safe direction beats both alternatives - one more increment
       would carry out of the count bits into the layout id (a type-
       confusion primitive on the release dispatch), and a wrap to zero
       would free a live object. The single masked comparison covers both
       kinds: the program bit alone already exceeds the mask. */
    return (rc & (PS_RC_PROGRAM | PS_RC_COUNT_MASK)) >= PS_RC_COUNT_MASK;
}

/* The retain/release pair (stage 2 of #2337): memory backing a string
   value is a heap object whose refcount word sits at data - 8. Retain
   increments, release decrements and frees at zero. Both lead with the
   immortal test: compile-time constants carry the program-lifetime bit
   and the all-ones count, so a pair on one is a no-op costing one bit
   test each — constants are free to share exactly as the design says.

   Stage-2a discipline: every object is born count-1 and insertion has
   not begun, so the first release of any backing still drops the count
   to zero and frees — byte-identical behavior to stage 1. The counting
   uses the non-atomic owner fast path until the process starts its first
   thread, then escalates every later pair to atomic RMWs. The per-object
   biased-rc machinery of the design replaces that conservative escalation
   in the generalized stage. */
static inline void ps_str_retain(char *data) {
    if (data == NULL) {
        return;
    }
    uint64_t *word = (uint64_t *)(data - 8);
    uint64_t rc = *word;
    if (ps_rc_is_immortal(rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        (void)__atomic_add_fetch(word, 1, __ATOMIC_SEQ_CST);
        return;
    }
    *word = rc + 1;
}

static inline void ps_str_release(char *data) {
    if (data == NULL) {
        return;
    }
    uint64_t *word = (uint64_t *)(data - 8);
    uint64_t rc = *word;
    if (ps_rc_is_immortal(rc)) {
        return;
    }
    if (ps_rc_threaded()) {
        uint64_t next = __atomic_sub_fetch(word, 1, __ATOMIC_SEQ_CST);
        if (ps_rc_count(next) == 0) {
            ps_free(data - 8);
        }
        return;
    }
    uint32_t count = ps_rc_count(rc);
    if (count <= 1) {
        /* count 1 is the last reference: the object dies here. count 0
           is a double-release — the allocator's tripwires catch the
           shape downstream either way, since the memory is already gone. */
        ps_free(data - 8);
        return;
    }
    *word = rc - 1;
}


#endif
