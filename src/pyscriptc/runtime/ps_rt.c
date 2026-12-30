/* Small runtime linked beside emitted LLVM.

Lists and dicts are pointers, so assignment shares the buffer the way Python
does. A try runs its body as a callback: setjmp stays in ps_try_call, whose
frame is still live if the body raises. Arithmetic overflow stays an LLVM trap.
*/

#include "ps_rt.h"
#include <unistd.h>
#include "ps_rc.h"
#include "ps_case.c"

/* The in-flight exception cell. ps_exc.zig owns the machinery around it
   but the storage lives here: zig cannot export a threadlocal with
   hidden visibility (@export needs a comptime-resolvable target), and
   the embed archive contract (#2368) keeps this out of the consumer's
   dynamic table through the C units' -fvisibility=hidden. Type-punned
   as void: only the zig exception core dereferences it. */
_Thread_local void *ps_current;

#include <float.h>
#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <errno.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The empty backing is an immortal heap object like the compile-time
   constants: the rc word leads, the NUL byte answers at data - 8 + 8. */
char ps_empty_backing[16] = {'\xff', '\xff', '\xff', '\xff', 1, 0, 0, 0x80, 0};


/* CPython's IndexError message names the container kind. */
static void ps_index_error(const char *what) {
    char msg[64];
    snprintf(msg, sizeof msg, "%s index out of range", what);
    ps_raise_cstr(PS_INDEX, msg);
}

static int64_t ps_index(int64_t len, int64_t i, const char *what) {
    if (i < 0) {
        i += len;
    }
    if (i < 0 || i >= len) {
        ps_index_error(what);
    }
    return i;
}

/* The LSan root set of intentionally live heap objects. Stage 2 still
   leaks escaping objects by design; the root set is how that design stays
   distinguishable from an accidental leak under the sanitizer. Unlike the
   first arena-only registry this set also supports removal: a counted
   object that dies leaves the root set before its memory returns to the
   allocator, so the root cannot go stale or grow with churn. */


/* The anchoring entry the runtime modules that allocate their own heap
   objects call (ps_dyn.c: the dynamic value's cell). Same rule as the
   registry comment above: nothing is freed, the anchor keeps LSan silent. */
/* Retain the backing of one str/bytes cell copied into a second owning
   container. Scalar cells carry no object reference, so the size test is
   the whole type test the runtime layout has. */
/* The generic object retain: half of the container-store rule for object
   members (arc-port-design.md section 5) - a container increfs what it
   stores. Unlike the release the increment needs no layout dispatch:
   every heap object's rc word is the first member, so the bump is the
   same shape for all of them. */
/* Stage 2's proven-nonescaping list[str] teardown: release one counted
   shell reference. At zero, release the container-owned reference of every
   str/bytes cell, then free the shell and its arrays. The compiler-owned
   iteration alias is counted too: rebinding the source list inside a for
   loop must leave the loop's original sequence alive. */
/* The rebind form: a self-assignment keeps the same container alive, so the
   teardown is a no-op when the old and new sequence pointers agree. */
/* Stage 3's scalar-element variant: the members are inline ints, floats or
   bools, so there is no member walk - the counting discipline is identical
   and the teardown frees the shell and its arrays directly. The compiler
   picks the entry point from the sequence's static element type; mixing
   them up is exactly the unshaped-memory class the layout canary exists to
   catch. */
/* Stage 3's generalized teardown: one counted shell reference ends; at
   zero the member walk is driven by the cell_kind tag - scalar cells
   inline, buf cells release their backing, object cells release the
   object recursively through ps_obj_release. */
/* The generic object release: dispatch on the rc word's layout id. Every
   refcounted object carries its type identity there (arc-port-design.md
   section 1), which is what makes container-member recursion possible
   without the container knowing the member's static type. Layouts without
   a teardown row yet leak rather than misrelease - the safe direction
   until their increment lands. */
/* The membership index of a sequence used as a set (#382). A set is a
   sequence, and `s.add(x)` lowers to a containment test plus a push, so
   the linear `ps_seq_has_*` scan made every add O(n). The index is a
   hash table over the cells, built once the sequence is long enough for
   the linear scan to dominate (PS_IDX_MIN, so short sequences never pay
   for it), and dropped by any mutation that moves cells around. */

/* Build a fresh probe table of `n` slots (a power of two) from the cells.
   An indexed push grows the table by doubling it rather than re-deriving its
   size from the length: deriving it from the length lands the new table at
   exactly load one half, so the next push overflows it again and rebuilds a
   second time, which doubles the rehash work of every doubling. */
/* Build the index when the caller asks for the kind the cells carry and the
   sequence is long enough to pay for it. Returns 1 when the index is live. */
/* The cell holding key, or -1 when it is absent. */
/* Drop the membership index: a mutation that moves cells around (an
   insert, a remove, a splice, a sort, a reverse) invalidates it. The next
   containment test rebuilds it from the cells. */
/* Grow the hash cache along with the data array, so a push into a live
   index never writes past the cache. */
/* A push keeps a live index in sync when the table still has room; the
   table grows through a rebuild like the map index does. The hash cache
   rides the same capacity as the data array (ps_seq_gap grows it). */
/* Emitted-code replacement of a str/bytes element. The caller has already
   acquired the container-owned reference of the incoming value, so the old
   cell's reference can end after the copy even when old and new are the
   same object. Runtime-internal sequence construction keeps using the
   plain ps_seq_set move primitive. */
static int ps_buf_eq(PsBuf a, PsBuf b) {
    if (a.len != b.len) {
        return 0;
    }
    if (a.len == 0) {
        return 1;
    }
    return memcmp(a.data, b.data, (size_t)a.len) == 0;
}

/* Splitmix64 for int keys and FNV-1a for str keys: the map's key hashes.
   Both mix all input bits, so sequential int keys land on scattered slots
   and a str key uses every byte. */

/* The probe table is a power of two with two slots per dense row, so the
   load never passes one half and a probe always ends on an empty slot. */
/* Rebuild the probe table from the cached hashes. The hashes live in their
   own array, so a rebuild (a bigger table, or a table full of tombstones)
   never re-hashes a string. */
/* The untagged legacy entry point: kind 0, the leak-safe default. */
/* The dense row holding key, or -1 when it is absent. The probe walks live
   keys and tombstones until an empty slot ends the chain; a hit compares
   the cached hash first, then the key bytes, so a miss on a str key never
   re-reads the string. */
/* Emitted-code owning put: the caller has already acquired any str/bytes
   key/value references it is offering to the container. On replacement the
   old value reference ends, and the speculative incoming key reference ends
   because the first equal key stays in the map. */
/* The object-valued twin: the overwrite path ends the container reference
   of the replaced shell, where the str twin releases the backing. */
/* The map twin of ps_seq_release_objects: the teardown a proven
   nonescaping dict with shell values gets at scope exit. The entry point
   is a static emission choice - vals must be pointer-sized shells, and
   the guard below keeps a mistagged call leak-safe instead of corrupt.
   Str keys are container-owned since the owning put retains them, so the
   walk ends that reference per live row; int keys carry no memory. Tuple
   keys are rc-first runtime records in the PS_LAYOUT_TUPLE_KEY family, so the
   zig map walk ends their container reference the same way. */
/* Delete the key the probe finds: the dense row is marked dead and its slot
   becomes a tombstone, so the probe chain of the other keys stays intact and
   the survivors keep their insertion order. The order cache is stale after
   this, and ps_map_row_at rebuilds it on the next iteration. */
/* Owning-delete twin for emitted str/bytes dictionaries. Capture the row's
   owned references before the dense row is marked dead, then end them after
   removal; caller-held references to the same objects stay independent. */
/* Drop every key: the probe table is emptied and the dense rows are
   released, so the map is empty but keeps its capacity. */
/* The dense row of the live key at iteration position p: order[p] when the
   order cache is current, else a rebuild first. Callers walk positions 0
   .. len-1, so one rebuild serves a whole iteration. */
static int ps_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f' || c == 0x1c ||
           c == 0x1d || c == 0x1e || c == 0x1f;
}

static void ps_view(PsBuf *out, const char *p, int64_t n) {
    out->len = n;
    out->data = n == 0 ? &ps_empty_byte : (char *)p;
}

void ps_buf_view(PsBuf *out, const char *p, int64_t n) { ps_view(out, p, n); }

char *ps_str_backing(int64_t n) {
    /* The backing bytes of a string value as a heap object: the refcount
       word in front (ps_rc.h), the bytes after it, so the word lives at
       data - 8 exactly as the object layout specifies. Zero-terminated
       at [n] the way every backing in the runtime is. */
    if (n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    char *base = ps_alloc((size_t)n + 1 + 8);
    if (base == NULL) {
        abort();
    }
    *(uint64_t *)base = ps_rc_new(PS_LAYOUT_STR);
    base[8 + n] = '\0';
    return base + 8;
}

void ps_buf_copy(PsBuf *out, const char *p, int64_t n) {
    if (n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    char *q = ps_str_backing(n);
    if (n > 0) {
        memcpy(q, p, (size_t)n);
    }
    out->len = n;
    out->data = q;
}

/* Iteration memo (issue #1936): ps_str_counts and ps_all_ascii scan the
   whole string on every call, so a `for ch in s` loop costs O(n^2).
   Strings are immutable, so (p, n) identifies one byte sequence while the
   backing stays alive; under ARC the memo owns one reference per slot so
   the address cannot be reused beneath a later lookup. Thread-local like
   the rest of the runtime's mutable state, so no locking. */
static void ps_memo_pin(const char **slot, const char *p) {
    if (*slot == p) {
        return;
    }
    ps_rt_str_retain((char *)p);
    if (*slot != NULL) {
        ps_rt_str_release((char *)*slot);
    }
    *slot = p;
}
/* Four slots per memo, round-robin replacement (issue #1952): the
   one-entry shape ping-ponged whenever a scan alternated between the
   source string and a slice of 64+ bytes - the slice evicted the
   source's entry every round and the resumed scan re-walked from byte
   zero, an O(n^2) cliff exactly at the small-string threshold. Four
   slots cover the scan/slice/chunk alternation depth of real consumers
   at negligible lookup cost, and stay exact: entries are keyed on the
   (p, n) identity, so a hit never answers for the wrong string. */
#define PS_MEMO_SLOTS 4
static _Thread_local const char *ps_scan_memo_p[PS_MEMO_SLOTS] = {NULL, NULL, NULL, NULL};
static _Thread_local int64_t ps_scan_memo_n[PS_MEMO_SLOTS] = {-1, -1, -1, -1};
static _Thread_local int64_t ps_scan_memo_chars[PS_MEMO_SLOTS] = {0, 0, 0, 0};
static _Thread_local int32_t ps_scan_memo_ascii[PS_MEMO_SLOTS] = {0, 0, 0, 0};
static _Thread_local int64_t ps_scan_memo_lastna_bound[PS_MEMO_SLOTS] = {-1, -1, -1, -1};

/* The bound is exact for entries produced by a real scan. A seeded slice
   copy may use its top byte as a conservative upper bound instead: the
   contained-suffix test only needs "no non-ascii byte after this point",
   so an upper bound can miss a shortcut but can never answer one wrongly. */
/* The memoless one-pass scan both the memoized entry and the raw internal
   entries share. Runtime-internal consumers scanning memory outside the
   program's backing economy (transient grow buffers, parser intermediates)
   must use the raw entries: the memo pins its keys, and pinning memory the
   program does not count corrupts the economy it was never part of. */
/* The scan hot loop is word-at-a-time: the byte loop's conditional
   increment and lastna store defeat vectorization, and this pass runs
   once per str slot reload, so it dominates concat-heavy loops. SSE2 is
   baseline on every x86_64 target; elsewhere a SWAR-64 step does the
   same reductions eight bytes at a time. lastna - the memo machinery's
   contained-suffix bound - only matters when the string is non-ascii,
   so it is answered by one backward walk in that case alone instead of
   a tracked store per byte. */
#if defined(__SSE2__)
#include <emmintrin.h>
#endif

static void ps_str_scan_core(int64_t n, const char *p, int64_t *nchars, int32_t *ascii_out, int64_t *lastna_out) {
    int64_t chars = 0;
    int64_t i = 0;
    int anyhigh = 0;
#if defined(__SSE2__)
    const __m128i c80 = _mm_set1_epi8((char)0x80);
    const __m128i cC0 = _mm_set1_epi8((char)0xC0);
    int64_t ncont = 0;
    for (; i + 16 <= n; i += 16) {
        __m128i v = _mm_loadu_si128((const __m128i *)(p + i));
        __m128i top2 = _mm_and_si128(v, cC0);
        __m128i iscont = _mm_cmpeq_epi8(top2, c80);
        ncont += __builtin_popcount((unsigned)_mm_movemask_epi8(iscont));
        if (_mm_movemask_epi8(v) != 0) {
            anyhigh = 1;
        }
    }
    chars = i - ncont;
#else
    const uint64_t hbit7 = UINT64_C(0x8080808080808080);
    for (; i + 8 <= n; i += 8) {
        uint64_t w;
        memcpy(&w, p + i, 8);
        uint64_t m7 = w & hbit7;
        uint64_t m6at7 = (w << 1) & hbit7;
        uint64_t cont = m7 & ~m6at7;
        chars += 8 - (int64_t)__builtin_popcountll(cont);
        if ((w & hbit7) != 0) {
            anyhigh = 1;
        }
    }
#endif
    for (; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if ((c & 0xC0) != 0x80) {
            chars++;
        }
        if (c >= 0x80) {
            anyhigh = 1;
        }
    }
    int32_t ascii = 1;
    int64_t lastna = -1;
    if (anyhigh) {
        ascii = 0;
        for (int64_t j = n - 1; j >= 0; j--) {
            if ((unsigned char)p[j] >= 0x80) {
                lastna = j;
                break;
            }
        }
    }
    *nchars = chars;
    *ascii_out = ascii;
    *lastna_out = lastna;
}

static void ps_scan_memo_store(int64_t n, const char *p, int64_t chars, int32_t ascii, int64_t lastna) {
    /* Same-string slot reuse, like the walk memo: the large source of a
       scan/slice alternation keeps its slot across the rounds, and the
       one-shot slices rotate through the rest. Without the reuse the
       round-robin alone still evicted the source every few slices and
       the rescan stayed superlinear (issue #1952). */
    int slot = -1;
    for (int s = 0; s < PS_MEMO_SLOTS; s++) {
        if (p == ps_scan_memo_p[s] && n == ps_scan_memo_n[s]) {
            slot = s;
            break;
        }
    }
    if (slot < 0) {
        /* Evict the smallest entry, not the round-robin next: a rescan
           costs proportionally to n, so the cheapest eviction victim is
           the smallest string, and the large source of a scan/slice
           alternation keeps its slot no matter how many one-shot slices
           cycle through the rest (issue #1952). */
        slot = 0;
        for (int s = 0; s < PS_MEMO_SLOTS; s++) {
            if (ps_scan_memo_n[s] < ps_scan_memo_n[slot]) {
                slot = s;
            }
        }
    }
    ps_memo_pin(&ps_scan_memo_p[slot], p);
    ps_scan_memo_n[slot] = n;
    ps_scan_memo_chars[slot] = chars;
    ps_scan_memo_ascii[slot] = ascii;
    ps_scan_memo_lastna_bound[slot] = lastna;
}

static void ps_str_scan(int64_t n, const char *p, int64_t *nchars, int32_t *ascii_out) {
    /* Small strings are cheaper to scan than to key, and letting them
       touch the memo would evict the large entries every time a loop
       alternates between the source string and its one-character views
       (the iteration shape of issue #1936). */
    if (n < 64) {
        int64_t small_chars = 0;
        int32_t small_ascii = 1;
        for (int64_t i = 0; i < n; i++) {
            unsigned char c = (unsigned char)p[i];
            if ((c & 0xC0) != 0x80) {
                small_chars++;
            }
            if (c >= 0x80) {
                small_ascii = 0;
            }
        }
        *nchars = small_chars;
        *ascii_out = small_ascii;
        return;
    }
    for (int slot = 0; slot < PS_MEMO_SLOTS; slot++) {
        if (p == ps_scan_memo_p[slot] && n == ps_scan_memo_n[slot]) {
            *nchars = ps_scan_memo_chars[slot];
            *ascii_out = ps_scan_memo_ascii[slot];
            return;
        }
    }
    /* Contained-suffix hit (issue #2158): a consuming loop slices a moving
       window out of one backing - `rest = rest[50:]` and the next read -
       so the (p, n) identity never repeats and the exact memo misses every
       round, one O(len) rescan per round over the shrinking rest, O(n^2)
       on the volume. The scan's answers are exact for any contained range
       whose start sits past the cached extent's non-ascii upper bound: that
       range is all ascii, so its code-point count is its byte count. The
       entries are immutable strings in never-reused memory, so the byte
       comparison needs no revalidation. A contained range that does cross
       a non-ascii byte cannot be answered exactly and falls through to
       the scan. */
    for (int slot = 0; slot < PS_MEMO_SLOTS; slot++) {
        const char *base = ps_scan_memo_p[slot];
        int64_t blen = ps_scan_memo_n[slot];
        if (base == NULL || blen < 0) {
            continue;
        }
        if (p >= base && p + n <= base + blen
            && (ps_scan_memo_lastna_bound[slot] < 0 || base + ps_scan_memo_lastna_bound[slot] < p)) {
            *nchars = n;
            *ascii_out = 1;
            return;
        }
    }
    /* Scanning without an early exit lets the compiler vectorize the
       reduction, which matters because the answer is almost always
       "all of it is ascii" and the scan reaches the end anyway. */
    int64_t chars = 0;
    int32_t ascii = 1;
    int64_t lastna = -1;
    ps_str_scan_core(n, p, &chars, &ascii, &lastna);
    ps_scan_memo_store(n, p, chars, ascii, lastna);
    *nchars = chars;
    *ascii_out = ascii;
}

/* Copy a step-1 string slice and seed the scan memo with the facts the
   slice arithmetic already knows. Without the seed a consuming loop such
   as `rest = rest[50:]` scans every freshly copied backing once just to
   answer its first length or slice bound, adding one O(len) pass per round
   on top of the copy itself. Well-formed UTF-8 uses multiple bytes for
   every non-ASCII code point, so byte length equals code-point count exactly
   when the copied range is ASCII. For a non-ASCII copy the last
   non-ascii position is not known without another pass, so the memo gets
   the conservative top bound: that can only miss a contained-suffix
   shortcut, never answer one incorrectly. */
static void ps_str_copy_scan_seeded(PsBuf *out, const char *p, int64_t n, int64_t chars) {
    ps_buf_copy(out, p, n);
    if (n >= 64) {
        int32_t ascii = n == chars ? 1 : 0;
        int64_t lastna_bound = n - 1;
        if (ascii) {
            lastna_bound = -1;
        }
        ps_scan_memo_store(n, out->data, chars, ascii, lastna_bound);
    }
}

void ps_str_counts(int64_t n, const char *p, int64_t *nchars, int32_t *flags) {
    /* One pass over the UTF-8 bytes: the code-point count and the ASCII
       flag. A continuation byte (10xxxxxx) never starts a code point, so
       the count is the number of bytes that are not continuations. The
       input is a well-formed UTF-8 buffer by construction (every producer
       encodes through ps_utf8_encode or the compiler's literal path), so
       the walk does not re-validate; ps_utf8_decode owns rejection. */
    int64_t chars = 0;
    int32_t ascii = 1;
    ps_str_scan(n, p, &chars, &ascii);
    if (nchars != NULL) {
        *nchars = chars;
    }
    if (flags != NULL) {
        *flags = ascii ? PS_STR_FLAG_ASCII : 0;
    }
}

void ps_str_header(int64_t nbytes, const char *p, int64_t *nchars, int32_t *flags, PsBuf *out) {
    out->len = nbytes;
    out->data = (char *)p;
    ps_str_counts(nbytes, p, nchars, flags);
}

/* ---- UTF-8 cursor helpers (S2, issue #474) ----

A code point is 1 to 4 bytes. The helpers below walk and measure UTF-8 on
buffers the producers already validated (the compiler's literal path and
ps_utf8_decode both reject malformed input), so the fast paths do not
re-check every byte. The ASCII flag makes every ASCII string O(1): the
code-point index is the byte offset. */

int ps_utf8_len(unsigned char c) {
    if (c < 0x80) {
        return 1;
    }
    if ((c & 0xE0) == 0xC0) {
        return 2;
    }
    if ((c & 0xF0) == 0xE0) {
        return 3;
    }
    return 4;
}

/* The byte offset of code point `i` (negative wraps like ps_index), or -1
   when `i` is out of range. A negative index needs the full count first, so
   it pays the same one pass the count itself costs. */
/* The walk memo of ps_str_offset (issue #1936): iteration asks for
   monotonically increasing or decreasing code-point indexes, so
   remembering the last (index, byte offset) pair of a string turns each
   step of a `for ch in s` loop or a reverse scan into one code-point
   decode instead of a walk from byte zero. Sound for the same reason as
   the scan memo: the slot owns the backing it keys, so the address cannot
   be reused beneath the memo. A miss - random access or a different
   string - simply walks from the start as before. */
static _Thread_local const char *ps_walk_memo_p[PS_MEMO_SLOTS] = {NULL, NULL, NULL, NULL};
static _Thread_local int64_t ps_walk_memo_n[PS_MEMO_SLOTS] = {-1, -1, -1, -1};
static _Thread_local int64_t ps_walk_memo_idx[PS_MEMO_SLOTS] = {-1, -1, -1, -1};
static _Thread_local int64_t ps_walk_memo_off[PS_MEMO_SLOTS] = {0, 0, 0, 0};

static int64_t ps_str_offset_core(int64_t n, const char *p, int64_t i, int64_t at, int64_t seen) {
    while (at < n && seen < i) {
        at += ps_utf8_len((unsigned char)p[at]);
        seen++;
    }
    return seen == i ? at : -1;
}

/* Backward walk from a memo position. UTF-8 continuation bytes carry the
   10xxxxxx tag, so the previous lead byte is the nearest preceding byte
   without that tag. The runtime only stores well-formed UTF-8 in str; the
   at > 0 guard keeps a malformed byte stream from walking before the
   backing instead of trusting that invariant blindly. */
static int64_t ps_str_offset_back_core(const char *p, int64_t i, int64_t at, int64_t seen) {
    while (at > 0 && seen > i) {
        at--;
        while (at > 0 && ((unsigned char)p[at] & 0xC0) == 0x80) {
            at--;
        }
        seen--;
    }
    return seen == i ? at : -1;
}

/* The memoless entry for memory outside the program backing economy. */
int64_t ps_str_offset_raw(int64_t n, const char *p, int64_t i) {
    if (i < 0) {
        int64_t chars = 0;
        int32_t ascii = 1;
        int64_t lastna = -1;
        ps_str_scan_core(n, p, &chars, &ascii, &lastna);
        i += chars;
        if (i < 0) {
            return -1;
        }
    }
    return ps_str_offset_core(n, p, i, 0, 0);
}

int64_t ps_str_offset(int64_t n, const char *p, int64_t i) {
    int64_t at = 0;
    int64_t seen = 0;
    int use_back = 0;
    if (i < 0) {
        int64_t chars = 0;
        int32_t ascii = 1;
        ps_str_scan(n, p, &chars, &ascii);
        i += chars;
        if (i < 0) {
            return -1;
        }
    }
    for (int slot = 0; slot < PS_MEMO_SLOTS; slot++) {
        int64_t memo_idx;
        int64_t memo_off;
        if (p != ps_walk_memo_p[slot] || n != ps_walk_memo_n[slot] || ps_walk_memo_idx[slot] < 0) {
            continue;
        }
        memo_idx = ps_walk_memo_idx[slot];
        memo_off = ps_walk_memo_off[slot];
        if (memo_idx <= i) {
            at = memo_off;
            seen = memo_idx;
        } else if (memo_idx - i < i) {
            /* A backward memo only wins when it is closer than byte zero;
               random access must not turn one high walk into another. */
            at = memo_off;
            seen = memo_idx;
            use_back = 1;
        }
        break;
    }
    int64_t result;
    if (use_back) {
        result = ps_str_offset_back_core(p, i, at, seen);
    } else {
        result = ps_str_offset_core(n, p, i, at, seen);
    }
    seen = i;
    if (result >= 0) {
        at = result;
        /* Replace the slot this string already owns when it has one, so a
           backward-and-forward access pattern does not burn two slots on
           one string; otherwise round-robin. */
        int slot = -1;
        for (int s = 0; s < PS_MEMO_SLOTS; s++) {
            if (p == ps_walk_memo_p[s] && n == ps_walk_memo_n[s]) {
                slot = s;
                break;
            }
        }
        if (slot < 0) {
            /* Evict the smallest entry, same argument as the scan memo:
               a walk restart costs proportionally to the position, and
               positions scale with n (issue #1952). */
            slot = 0;
            for (int s = 0; s < PS_MEMO_SLOTS; s++) {
                if (ps_walk_memo_n[s] < ps_walk_memo_n[slot]) {
                    slot = s;
                }
            }
        }
        ps_memo_pin(&ps_walk_memo_p[slot], p);
        ps_walk_memo_n[slot] = n;
        ps_walk_memo_idx[slot] = seen;
        ps_walk_memo_off[slot] = at;
    }
    return result;
}

/* The byte width of the code point at `at` (a lead byte position). */
static int64_t ps_str_char_len(int64_t n, const char *p, int64_t at) {
    int w = ps_utf8_len((unsigned char)p[at]);
    return at + w <= n ? w : n - at;
}

/* The ASCII flag decides the fast path; a buffer whose bytes are all below
   0x80 is the same question the flag answers for well-formed input. */
static int ps_all_ascii(int64_t n, const char *p) {
    /* The memoized scan answers this: iteration over one string hits the
       cache after the first character (issue #1936). */
    int64_t chars = 0;
    int32_t ascii = 1;
    ps_str_scan(n, p, &chars, &ascii);
    return ascii;
}

/* The code-point length of the buffer. */
int64_t ps_str_nchars(int64_t n, const char *p) {
    /* The memoized scan answers the count too, so a loop whose header
       recomputes the length every iteration stays linear (issue #1936). */
    int64_t chars = 0;
    int32_t ascii = 1;
    ps_str_scan(n, p, &chars, &ascii);
    return chars;
}

/* The memoless count for memory outside the program backing economy. */
int64_t ps_str_nchars_raw(int64_t n, const char *p) {
    int64_t chars = 0;
    int32_t ascii = 1;
    int64_t lastna = -1;
    ps_str_scan_core(n, p, &chars, &ascii, &lastna);
    return chars;
}

void ps_grow_init(PsGrow *g) {
    g->data = NULL;
    g->len = 0;
    g->cap = 0;
}

void ps_grow_add(PsGrow *g, const char *p, int64_t n) {
    if (n < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    if (n > INT64_MAX - g->len - 1) {
        ps_raise_code(PS_OVERFLOW);
    }
    if (g->len + n + 1 > g->cap) {
        int64_t cap = g->cap == 0 ? 32 : g->cap;
        while (cap < g->len + n + 1) {
            if (cap > INT64_MAX / 2) {
                ps_raise_code(PS_OVERFLOW);
            }
            cap *= 2;
        }
        char *data = realloc(g->data, (size_t)cap);
        if (data == NULL) {
            abort();
        }
        g->data = data;
        g->cap = cap;
    }
    if (n > 0) {
        memcpy(g->data + g->len, p, (size_t)n);
    }
    g->len += n;
    g->data[g->len] = '\0';
}

void ps_grow_byte(PsGrow *g, unsigned char c) {
    char ch = (char)c;
    ps_grow_add(g, &ch, 1);
}

void ps_grow_finish(PsGrow *g, PsBuf *out) {
    if (g->data == NULL) {
        /* The plain finish answers plain memory in every case: the consumers
           pair it with the system free, so the empty answer cannot be the
           backing copy ps_buf_copy produces. */
        char *empty = malloc(1);
        if (empty == NULL) {
            abort();
        }
        empty[0] = '\0';
        out->len = 0;
        out->data = empty;
        return;
    }
    out->len = g->len;
    out->data = g->data;
    g->data = NULL;
    g->len = 0;
    g->cap = 0;
}

void ps_grow_finish_str(PsGrow *g, PsBuf *out) {
    /* The escaping-string variant: the finished bytes become backing-
       object memory. Stage 1 copies rather than rewrapping the grow
       buffer in place - the headroom-preserving version is the follow-up
       the stage gate measures; the word is written, never read, so the
       copy is the only behavioral difference and it is invisible. */
    ps_buf_copy(out, g->data == NULL ? "" : g->data, g->len);
    free(g->data);
    g->data = NULL;
    g->len = 0;
    g->cap = 0;
}

void ps_str_get(int64_t n, char *p, int64_t i, PsBuf *out) {
    /* s[i] is the i-th code point: a one-byte view on an ASCII string (the
       byte offset is the index), the scanned offset otherwise. */
    if (ps_all_ascii(n, p)) {
        i = ps_index(n, i, "string");
        ps_buf_copy(out, p + i, 1);
        return;
    }
    int64_t at = ps_str_offset(n, p, i);
    if (at < 0) {
        ps_index(ps_str_nchars(n, p), i, "string");
    }
    ps_buf_copy(out, p + at, ps_str_char_len(n, p, at));
}

int64_t ps_buf_at(int64_t n, char *p, int64_t i) {
    i = ps_index(n, i, "string");
    return (unsigned char)p[i];
}

static void ps_trim(int64_t n, const char *p, int which, PsBuf *out) {
    int64_t i = 0;
    int64_t j = n;
    if (which != 2) {
        while (i < j && ps_space((unsigned char)p[i])) {
            i++;
        }
    }
    if (which != 1) {
        while (j > i && ps_space((unsigned char)p[j - 1])) {
            j--;
        }
    }
    ps_buf_copy(out, p + i, j - i);
}

void ps_str_strip(int64_t n, char *p, PsBuf *out) { ps_trim(n, p, 0, out); }
void ps_str_lstrip(int64_t n, char *p, PsBuf *out) { ps_trim(n, p, 1, out); }
void ps_str_rstrip(int64_t n, char *p, PsBuf *out) { ps_trim(n, p, 2, out); }

int32_t ps_str_startswith(int64_t n, char *p, int64_t pn, char *pp) {
    if (pn > n) {
        return 0;
    }
    if (pn == 0) {
        return 1;
    }
    return memcmp(p, pp, (size_t)pn) == 0;
}

int32_t ps_str_endswith(int64_t n, char *p, int64_t pn, char *pp) {
    if (pn > n) {
        return 0;
    }
    if (pn == 0) {
        return 1;
    }
    return memcmp(p + (n - pn), pp, (size_t)pn) == 0;
}

/* Substring scanning goes through KMP (issue #2341): the scan pointer never
   revisits a byte, so the worst case is linear in the scan length where the
   naive memcmp loop it replaces went quadratic on large repetitive inputs.
   The zig unit carries the twin implementation for the mir lane. */
static void ps_kmp_build(int64_t sn, const char *sp, int64_t *table) {
    int64_t i;
    table[0] = 0;
    for (i = 1; i < sn; i++) {
        int64_t l = table[i - 1];
        while (l > 0 && sp[i] != sp[l]) {
            l = table[l - 1];
        }
        if (sp[i] == sp[l]) {
            l += 1;
        }
        table[i] = l;
    }
}

static int64_t ps_kmp_pass(const char *p, int64_t start, int64_t end, int64_t sn, const char *sp,
                           const int64_t *table) {
    int64_t q = 0;
    int64_t i;
    for (i = start; i < end; i++) {
        char c = p[i];
        while (q > 0 && sp[q] != c) {
            q = table[q - 1];
        }
        if (sp[q] == c) {
            q += 1;
        }
        if (q == sn) {
            return i + 1 - sn;
        }
    }
    return -1;
}

static int64_t ps_sub_pass(const char *p, int64_t start, int64_t end, int64_t sn, const char *sp) {
    int64_t *table;
    int64_t out;
    int64_t i;
    if (sn <= 0 || end <= start || end - start < sn) {
        return -1;
    }
    table = (int64_t *)malloc((size_t)sn * sizeof(int64_t));
    if (table == NULL) {
        /* Allocation failure is no reason to change the answer: the naive
           scan answers the same, only slower. */
        for (i = start; i + sn <= end; i++) {
            if (memcmp(p + i, sp, (size_t)sn) == 0) {
                return i;
            }
        }
        return -1;
    }
    ps_kmp_build(sn, sp, table);
    out = ps_kmp_pass(p, start, end, sn, sp, table);
    free(table);
    return out;
}

/* One linear pass collecting every non-overlapping occurrence start, in
   scan order, at most cap entries: split/replace scan their separators
   repeatedly, and the per-position memcmp loops they replaced went
   quadratic on large repetitive inputs the same way (issue #2341). */
static int64_t ps_scan_positions_c(const char *p, int64_t n, int64_t sn, const char *sp,
                                   int64_t *positions, int64_t cap) {
    int64_t count = 0;
    int64_t *table;
    int64_t i;
    int64_t q = 0;
    if (sn <= 0 || n < sn || cap <= 0) {
        return 0;
    }
    table = (int64_t *)malloc((size_t)sn * sizeof(int64_t));
    if (table == NULL) {
        i = 0;
        while (i + sn <= n && count < cap) {
            if (memcmp(p + i, sp, (size_t)sn) == 0) {
                positions[count++] = i;
                i += sn;
            } else {
                i++;
            }
        }
        return count;
    }
    ps_kmp_build(sn, sp, table);
    for (i = 0; i < n && count < cap; i++) {
        char c = p[i];
        while (q > 0 && sp[q] != c) {
            q = table[q - 1];
        }
        if (sp[q] == c) {
            q += 1;
        }
        if (q == sn) {
            positions[count++] = i + 1 - sn;
            q = 0;
        }
    }
    free(table);
    return count;
}

int64_t ps_str_find(int64_t n, char *p, int64_t pn, char *pp) {
    return ps_str_find_from(n, p, pn, pp, 0);
}

int64_t ps_str_find_from(int64_t n, char *p, int64_t pn, char *pp, int64_t start) {
    /* find over code points: the needle's UTF-8 bytes match at exactly one
       code-point boundary (UTF-8 is self-synchronizing, so a byte match
       inside a multi-byte code point cannot happen unless the offsets agree
       with a code-point boundary). The returned offset is already a
       code-point index only on ASCII; the general case counts the code
       points before the match. `start` is a code-point index that CPython
       wraps like a subscript (find("b", -2) searches from the second
       character back), clamped at 0; a start past the end misses unless
       the needle is empty and start is exactly the length (CPython's
       slice semantics: s[len:] is the empty string, s[len+1:] is out of
       range). */
    int64_t chars = ps_str_nchars(n, p);
    if (start < 0) {
        start += chars;
        if (start < 0) {
            start = 0;
        }
    }
    if (start > chars) {
        return -1;
    }
    if (pn == 0) {
        return start;
    }
    int64_t begin = ps_all_ascii(n, p) ? start : ps_str_offset(n, p, start);
    if (begin < 0) {
        return -1;
    }
    if (pn > n - begin) {
        return -1;
    }
    {
        int64_t at = ps_sub_pass(p, begin, n, pn, pp);
        if (at >= 0) {
            if (ps_all_ascii(n, p)) {
                return at;
            }
            return ps_str_nchars(at, p);
        }
    }
    return -1;
}

int32_t ps_str_eq(int64_t an, char *ap, int64_t bn, char *bp) {
    /* Code-point equality is byte equality: UTF-8 is a bijection between
       code-point sequences and byte sequences, so no decode is needed. */
    PsBuf a = {an, ap};
    PsBuf b = {bn, bp};
    return ps_buf_eq(a, b);
}

int64_t ps_cmp_int_float(int64_t a, double f, int32_t op) {
    /* An int against a float, compared exactly the way CPython does - the
       direct emitter's `_emit_int_float_compare` as a runtime helper so
       the MIR lane answers the same bits. Widening the int side rounds
       past 2**53, so `2**53 + 1 == 2.0**53` would answer True through a
       plain sitofp/fcmp pair. When g != f the rounding is monotone, so
       the ordering of a and f is the ordering of g and f (an equality is
       False). When g == f the two values are within one rounding step:
       the float is then integral, and an int64 compare against the
       truncation decides it. A float at or past 2**63 sits above every
       int64. NaN compares unordered, so `!=` is the only True.
       op: 0 is <, 1 is <=, 2 is >, 3 is >=, 4 is ==, 5 is != */
    double g = (double)a;
    int ne = f != g;
    int ne_out;
    if (op == 0 || op == 1) {
        ne_out = g < f;
    } else if (op == 2 || op == 3) {
        ne_out = g > f;
    } else {
        ne_out = op == 5;
    }
    int inr = f >= -9223372036854775808.0 && f < 9223372036854775808.0;
    double safe = inr ? f : 0.0;
    int64_t truncated = (int64_t)safe;
    int tie;
    switch (op) {
        case 0:
            tie = a < truncated;
            break;
        case 1:
            tie = a <= truncated;
            break;
        case 2:
            tie = a > truncated;
            break;
        case 3:
            tie = a >= truncated;
            break;
        case 4:
            tie = a == truncated;
            break;
        default:
            tie = a != truncated;
            break;
    }
    int above = op == 0 || op == 1 || op == 5;
    int tie_out = inr ? tie : above;
    return ne ? ne_out : tie_out;
}

int32_t ps_str_cmp(int64_t an, char *ap, int64_t bn, char *bp) {
    /* Code-point ordering is byte ordering: UTF-8 preserves code-point
       order, so a memcmp with a length tiebreak is CPython's `<`. */
    int64_t n = an < bn ? an : bn;
    int cmp = n == 0 ? 0 : memcmp(ap, bp, (size_t)n);
    if (cmp < 0) {
        return -1;
    }
    if (cmp > 0) {
        return 1;
    }
    if (an < bn) {
        return -1;
    }
    if (an > bn) {
        return 1;
    }
    return 0;
}

/* The case family. Each function walks code points; the ASCII bytes keep
   the old branch (no table hit), everything else looks up ps_case_map
   (Unicode 16.0.0, generated by scripts/gen_case_tables.py). The full mappings
   match CPython: an expansion (upper of the eszett, fold of the same,
   lower of the dotted I) emits every code point of the mapping. */

static const PsCaseRec *ps_case_find(uint32_t cp) {
    int64_t lo = 0;
    int64_t hi = PS_CASE_MAP_N;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_case_map[mid].cp < cp) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if (lo < PS_CASE_MAP_N && ps_case_map[lo].cp == cp) {
        return &ps_case_map[lo];
    }
    return NULL;
}

static const char *ps_case_exp(const PsCaseExp *table, int64_t n, uint32_t cp, uint32_t *len) {
    int64_t lo = 0;
    int64_t hi = n;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (table[mid].cp < cp) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    if (lo < n && table[lo].cp == cp) {
        *len = table[lo].len;
        return ps_case_pool + table[lo].off;
    }
    *len = 0;
    return NULL;
}

typedef enum {
    PS_CASE_TO_UPPER = 0,
    PS_CASE_TO_LOWER = 1,
    PS_CASE_TO_FOLD = 2,
    PS_CASE_TO_TITLE = 3
} PsCaseKind;

/* The Cased / Case_Ignorable properties from the generated tables. */
static int ps_case_cased(uint32_t cp) {
    if (cp < 0x80) {
        return (cp >= 'a' && cp <= 'z') || (cp >= 'A' && cp <= 'Z');
    }
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && (rec->flags & PS_CASE_F_CASED) != 0;
}

/* The Cased property for callers outside ps_rt.c (the S3 predicates in
   ps_more.c): shared with the case family so the property has one owner. */
int ps_str_cased(uint32_t cp) {
    return ps_case_cased(cp);
}

/* Whether the upper/lower mapping changes this code point, for callers
   outside ps_rt.c (the S3 predicates). The multi-character expansions (the
   eszett's upper is "SS") count as a change: CPython's isupper/islower
   follow the Unicode category (Lu and Lt are upper, Ll is lower), and an
   expansion source is by definition not its own opposite case (the eszett
   is Ll, the titlecase digraphs are Lt). */
int ps_str_upper_moves(uint32_t cp) {
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && rec->up != cp;
}

int ps_str_lower_moves(uint32_t cp) {
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && rec->lo != cp;
}

/* The one-character lower mapping re.I compares with. U+0130 is the only
   code point whose full lower() expands; its first character is 'i'. */
uint32_t ps_str_lower_cp(uint32_t cp) {
    const PsCaseRec *rec = ps_case_find(cp);
    if (rec == NULL) {
        return cp;
    }
    return rec->lo == PS_CASE_EXP ? 'i' : rec->lo;
}

/* The first code point at or after `from` that lower() changes, or -1. */
int64_t ps_str_next_lower_move(uint32_t from) {
    int64_t lo = 0;
    int64_t hi = PS_CASE_MAP_N;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_case_map[mid].cp < from) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    while (lo < PS_CASE_MAP_N && ps_case_map[lo].lo == ps_case_map[lo].cp) {
        lo++;
    }
    return lo < PS_CASE_MAP_N ? (int64_t)ps_case_map[lo].cp : -1;
}

static int ps_case_ignorable(uint32_t cp) {
    if (cp < 0x80) {
        return cp == 0x27 || cp == 0x2E || cp == 0x3A || cp == 0x5E || cp == 0x60;
    }
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL && (rec->flags & PS_CASE_F_IGNORABLE) != 0;
}

/* The Final_Sigma context: the sigma at `cps[at]` is final when preceded by
   a cased code point (skipping case-ignorables backwards) and not followed
   by one (skipping case-ignorables forwards, end of string counts as
   not-cased). */
static int ps_sigma_final(const uint32_t *cps, int64_t n, int64_t at) {
    int64_t j = at - 1;
    while (j >= 0 && ps_case_ignorable(cps[j])) {
        j--;
    }
    if (j < 0 || !ps_case_cased(cps[j])) {
        return 0;
    }
    int64_t k = at + 1;
    while (k < n && ps_case_ignorable(cps[k])) {
        k++;
    }
    return k >= n || !ps_case_cased(cps[k]);
}

/* Decode the code point starting at p[at] (n is the byte length). Writes
   the code point and its width; invalid UTF-8 cannot reach the case
   functions (the decoder validated the bytes). */
static void ps_case_decode(int64_t n, const char *p, int64_t at, uint32_t *cp, int *w) {
    unsigned char c = (unsigned char)p[at];
    if (c < 0x80) {
        *cp = c;
        *w = 1;
        return;
    }
    int width = ps_utf8_len(c);
    uint32_t v = 0;
    switch (width) {
    case 2:
        v = (uint32_t)(c & 0x1F);
        break;
    case 3:
        v = (uint32_t)(c & 0x0F);
        break;
    default:
        v = (uint32_t)(c & 0x07);
        break;
    }
    for (int k = 1; k < width && at + k < n; k++) {
        v = (v << 6) | (uint32_t)((unsigned char)p[at + k] & 0x3F);
    }
    *cp = v;
    *w = width;
}

/* Emit one code point as UTF-8. */
static void ps_case_emit_cp(PsGrow *g, uint32_t want) {
    if (want < 0x80) {
        ps_grow_byte(g, (unsigned char)want);
    } else if (want < 0x800) {
        ps_grow_byte(g, (unsigned char)(0xC0 | (want >> 6)));
        ps_grow_byte(g, (unsigned char)(0x80 | (want & 0x3F)));
    } else if (want < 0x10000) {
        ps_grow_byte(g, (unsigned char)(0xE0 | (want >> 12)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((want >> 6) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | (want & 0x3F)));
    } else {
        ps_grow_byte(g, (unsigned char)(0xF0 | (want >> 18)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((want >> 12) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | ((want >> 6) & 0x3F)));
        ps_grow_byte(g, (unsigned char)(0x80 | (want & 0x3F)));
    }
}

/* True when the code point's title mapping is the identity: the titlecase
   letters swapcase to themselves (unlike the digraph upper letters, whose
   title mapping moves). */
static int ps_case_is_title_identity(uint32_t cp) {
    uint32_t tlen = 0;
    const char *ts = ps_case_exp(ps_case_exp_title, PS_CASE_EXP_TITLE_N, cp, &tlen);
    if (ts == NULL) {
        /* Not in the specials table: the title mapping is the upper
           mapping, which differs for every char with both directions
           differing - the only callers of this predicate. */
        return 0;
    }
    char buf[4];
    int w = 0;
    if (cp < 0x80) {
        buf[w++] = (char)cp;
    } else if (cp < 0x800) {
        buf[w++] = (char)(0xC0 | (cp >> 6));
        buf[w++] = (char)(0x80 | (cp & 0x3F));
    } else if (cp < 0x10000) {
        buf[w++] = (char)(0xE0 | (cp >> 12));
        buf[w++] = (char)(0x80 | ((cp >> 6) & 0x3F));
        buf[w++] = (char)(0x80 | (cp & 0x3F));
    } else {
        buf[w++] = (char)(0xF0 | (cp >> 18));
        buf[w++] = (char)(0x80 | ((cp >> 12) & 0x3F));
        buf[w++] = (char)(0x80 | ((cp >> 6) & 0x3F));
        buf[w++] = (char)(0x80 | (cp & 0x3F));
    }
    return tlen == (uint32_t)w && memcmp(ts, buf, (size_t)w) == 0;
}

/* The lower mapping of one code point inside a sequence: the final-sigma
   rule maps U+03A3 to U+03C2 in final position. `cps` may be NULL when the
   caller only has the single code point (then the context is empty). */
static uint32_t ps_case_lower_cp(const uint32_t *cps, int64_t n, int64_t at, uint32_t cp) {
    if (cp == 0x3A3 && cps != NULL && ps_sigma_final(cps, n, at)) {
        return 0x3C2;
    }
    const PsCaseRec *rec = ps_case_find(cp);
    return rec != NULL ? rec->lo : cp;
}

/* The replacement for one code point under `kind`: appended to `g`.
   The title kind uses the title mapping (the specials table, then upper)
   at a word start and the lower mapping otherwise; lower expands the
   final sigma. Returns nothing; *prev_cased receives the Cased property
   of the input code point (the title word scan feeds it back). */
static void ps_case_apply(PsGrow *g, uint32_t cp, PsCaseKind kind, int title_first, const uint32_t *cps, int64_t n, int64_t at, int *prev_cased) {
    const PsCaseRec *rec = ps_case_find(cp);
    uint32_t want;
    /* The kind whose expansion table answers a PS_CASE_EXP want: the
       non-start path of title lowers, so its expansions are lower ones. */
    PsCaseKind exp_kind = kind;
    if (kind == PS_CASE_TO_UPPER) {
        want = rec != NULL ? rec->up : cp;
    } else if (kind == PS_CASE_TO_LOWER) {
        want = ps_case_lower_cp(cps, n, at, cp);
    } else if (kind == PS_CASE_TO_FOLD) {
        want = rec != NULL ? rec->fold : cp;
    } else {
        /* Title: the specials table first (the titlecase letters and the
           eszett), then the upper mapping for a word start, the lower
           mapping otherwise. */
        uint32_t tlen = 0;
        const char *ts = title_first ? ps_case_exp(ps_case_exp_title, PS_CASE_EXP_TITLE_N, cp, &tlen) : NULL;
        if (ts != NULL) {
            ps_grow_add(g, ts, (int64_t)tlen);
            *prev_cased = ps_case_cased(cp);
            return;
        }
        if (title_first) {
            want = rec != NULL ? rec->up : cp;
        } else {
            want = ps_case_lower_cp(cps, n, at, cp);
            exp_kind = PS_CASE_TO_LOWER;
        }
    }
    if (want == PS_CASE_EXP) {
        const PsCaseExp *table = exp_kind == PS_CASE_TO_UPPER ? ps_case_exp_up
                                 : exp_kind == PS_CASE_TO_LOWER ? ps_case_exp_lo
                                 : exp_kind == PS_CASE_TO_TITLE ? ps_case_exp_up
                                                              : ps_case_exp_fold;
        int64_t n_exp = exp_kind == PS_CASE_TO_UPPER ? PS_CASE_EXP_UP_N
                        : exp_kind == PS_CASE_TO_LOWER ? PS_CASE_EXP_LO_N
                        : exp_kind == PS_CASE_TO_TITLE ? PS_CASE_EXP_UP_N
                                                       : PS_CASE_EXP_FOLD_N;
        uint32_t len = 0;
        const char *s = ps_case_exp(table, n_exp, cp, &len);
        if (s != NULL && len > 0) {
            ps_grow_add(g, s, (int64_t)len);
            *prev_cased = ps_case_cased(cp);
            return;
        }
        /* The expansion table of this kind has no entry: fall through to
           the single-value path. */
    }
    /* A single-code-point mapping: emit the mapped value as UTF-8. The
       identity (want == cp) lands here too, which is the unmapped pass-
       through the case functions need. */
    ps_case_emit_cp(g, want);
    *prev_cased = ps_case_cased(cp);
}

/* Decode the whole byte string into a code-point array (allocation via
   malloc; the case functions abort on OOM like the rest of the runtime). */
static uint32_t *ps_casecps(int64_t n, const char *p, int64_t *out_n) {
    int64_t cap = n + 1;
    uint32_t *cps = malloc((size_t)cap * sizeof(uint32_t));
    if (cps == NULL) {
        abort();
    }
    int64_t at = 0;
    int64_t m = 0;
    while (at < n) {
        uint32_t cp;
        int w;
        ps_case_decode(n, p, at, &cp, &w);
        cps[m++] = cp;
        at += w;
    }
    *out_n = m;
    return cps;
}

static void ps_case_run(int64_t n, const char *p, PsCaseKind kind, PsBuf *out) {
    uint32_t *cps = NULL;
    int64_t m = 0;
    if (n > 0) {
        cps = ps_casecps(n, p, &m);
    }
    PsGrow g;
    ps_grow_init(&g);
    int word_start = 1;
    for (int64_t i = 0; i < m; i++) {
        int prev_cased = 0;
        ps_case_apply(&g, cps[i], kind, kind == PS_CASE_TO_TITLE && word_start, cps, m, i, &prev_cased);
        word_start = !prev_cased;
    }
    free(cps);
    ps_grow_finish_str(&g, out);
}

void ps_str_upper(int64_t n, char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_UPPER, out); }
void ps_str_lower(int64_t n, char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_LOWER, out); }
void ps_str_title(int64_t n, const char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_TITLE, out); }
void ps_str_capitalize(int64_t n, const char *p, PsBuf *out) {
    /* CPython's capitalize: the first code point takes the title mapping,
       every following one the context-aware lower (the final-sigma rule
       sees the whole string). */
    uint32_t *cps = NULL;
    int64_t m = 0;
    if (n > 0) {
        cps = ps_casecps(n, p, &m);
    }
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = 0; i < m; i++) {
        int prev_cased = 0;
        ps_case_apply(&g, cps[i], PS_CASE_TO_TITLE, i == 0, cps, m, i, &prev_cased);
    }
    free(cps);
    ps_grow_finish_str(&g, out);
}
void ps_str_casefold(int64_t n, const char *p, PsBuf *out) { ps_case_run(n, p, PS_CASE_TO_FOLD, out); }
void ps_str_swapcase(int64_t n, const char *p, PsBuf *out) {
    /* CPython's swapcase: a lower code point takes the full upper mapping,
       an upper one the context-aware lower (the final-sigma rule applies),
       everything else is identity. The tables classify a code point by
       which mapping directions differ from identity: only up differs means
       a lower char, only lo differs an upper char, and both differing is
       an Lt (title == identity, swaps to itself) or a digraph Lu (title !=
       identity, swaps down). */
    uint32_t *cps = NULL;
    int64_t m = 0;
    if (n > 0) {
        cps = ps_casecps(n, p, &m);
    }
    PsGrow g;
    ps_grow_init(&g);
    for (int64_t i = 0; i < m; i++) {
        uint32_t cp = cps[i];
        const PsCaseRec *rec = ps_case_find(cp);
        int up_diff = rec != NULL && rec->up != cp;
        int lo_diff = rec != NULL && rec->lo != cp;
        int prev_cased = 0;
        if (up_diff && !lo_diff) {
            ps_case_apply(&g, cp, PS_CASE_TO_UPPER, 0, cps, m, i, &prev_cased);
        } else if (lo_diff && (!up_diff || !ps_case_is_title_identity(cp))) {
            ps_case_apply(&g, cp, PS_CASE_TO_LOWER, 0, cps, m, i, &prev_cased);
        } else {
            ps_case_emit_cp(&g, cp);
        }
    }
    free(cps);
    ps_grow_finish_str(&g, out);
}

void ps_str_repeat(int64_t n, char *p, int64_t count, PsBuf *out) {
    if (count < 0 || n == 0) {
        count = 0;
    }
    if (count != 0 && n > INT64_MAX / count) {
        ps_raise_code(PS_OVERFLOW);
    }
    int64_t total = n * count;
    char *q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    for (int64_t i = 0; i < count; i++) {
        memcpy(q + i * n, p, (size_t)n);
    }
    q[total] = '\0';
    out->len = total;
    out->data = q;
}

void ps_str_replace(int64_t n, char *p, int64_t on, char *op, int64_t nn, char *np, PsBuf *out) {
    if (on == 0) {
        if (n > INT64_MAX - 1 || (nn > 0 && (n + 1) > INT64_MAX / nn)) {
            ps_raise_code(PS_OVERFLOW);
        }
        int64_t total = (n + 1) * nn + n;
        char *q = ps_str_backing((int64_t)(total));
        if (q == NULL) {
            abort();
        }
        char *w = q;
        for (int64_t i = 0; i < n; i++) {
            if (nn > 0) {
                memcpy(w, np, (size_t)nn);
                w += nn;
            }
            *w++ = p[i];
        }
        if (nn > 0) {
            memcpy(w, np, (size_t)nn);
            w += nn;
        }
        *w = '\0';
        out->len = total;
        out->data = q;
        return;
    }
    int64_t bound = n / on + 1;
    int64_t *positions = (int64_t *)malloc((size_t)(bound + 1) * sizeof(int64_t));
    int64_t count;
    int64_t total;
    char *q;
    char *w;
    int64_t prev = 0;
    if (positions == NULL) {
        abort();
    }
    count = ps_scan_positions_c(p, n, on, op, positions, bound);
    total = n + count * (nn - on);
    if (total < 0) {
        ps_raise_code(PS_OVERFLOW);
    }
    q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    w = q;
    for (int64_t k = 0; k < count; k++) {
        int64_t pos = positions[k];
        if (pos > prev) {
            memcpy(w, p + prev, (size_t)(pos - prev));
            w += pos - prev;
        }
        if (nn > 0) {
            memcpy(w, np, (size_t)nn);
            w += nn;
        }
        prev = pos + on;
    }
    if (prev < n) {
        memcpy(w, p + prev, (size_t)(n - prev));
        w += n - prev;
    }
    free(positions);
    *w = '\0';
    out->len = total;
    out->data = q;
}

static int64_t ps_double_to_i64(double y) {
    if (isnan(y)) {
        ps_raise_cstr(PS_VALUE, "cannot convert float NaN to integer");
    }
    if (isinf(y) || y >= 9223372036854775808.0 || y < -9223372036854775808.0) {
        ps_raise_cstr(PS_OVERFLOW, "cannot convert float to i64");
    }
    return (int64_t)y;
}

int64_t ps_float_to_int(double x) { return ps_double_to_i64(trunc(x)); }

int64_t ps_math_floor(double x) { return ps_double_to_i64(floor(x)); }
int64_t ps_math_ceil(double x) { return ps_double_to_i64(ceil(x)); }
int64_t ps_math_trunc(double x) { return ps_double_to_i64(trunc(x)); }

double ps_math_asin(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < -1.0 || x > 1.0) {
        ps_raise_cstr(PS_VALUE, "expected a number in range from -1 up to 1");
    }
    return asin(x);
}

double ps_math_acos(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < -1.0 || x > 1.0) {
        ps_raise_cstr(PS_VALUE, "expected a number in range from -1 up to 1");
    }
    return acos(x);
}

double ps_math_atan(double x) { return atan(x); }

static double ps_hyperbolic(double x, double (*fn)(double)) {
    double r = fn(x);
    if (isfinite(x) && isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_sinh(double x) { return ps_hyperbolic(x, sinh); }
double ps_math_cosh(double x) { return ps_hyperbolic(x, cosh); }
double ps_math_tanh(double x) { return tanh(x); }
double ps_math_asinh(double x) { return asinh(x); }

double ps_math_acosh(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < 1.0) {
        ps_raise_cstr(PS_VALUE, "expected argument value not less than 1");
    }
    return acosh(x);
}

double ps_math_atanh(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x <= -1.0 || x >= 1.0) {
        ps_raise_cstr(PS_VALUE, "expected a number between -1 and 1");
    }
    return atanh(x);
}

double ps_math_degrees(double x) { return x * (180.0 / 3.14159265358979323846); }
double ps_math_radians(double x) { return x * (3.14159265358979323846 / 180.0); }

double ps_math_fmod(double x, double y) {
    if (isnan(y)) {
        return y;
    }
    if (isinf(x) || y == 0.0) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    return fmod(x, y);
}

int64_t ps_math_factorial(int64_t n) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "factorial() not defined for negative values");
    }
    uint64_t acc = 1;
    for (int64_t i = 2; i <= n; i++) {
        uint64_t next = acc * (uint64_t)i;
        if (next / (uint64_t)i != acc) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
        acc = next;
    }
    return (int64_t)acc;
}

int64_t ps_math_lcm(int64_t a, int64_t b) {
    uint64_t ua = a < 0 ? 0 - (uint64_t)a : (uint64_t)a;
    uint64_t ub = b < 0 ? 0 - (uint64_t)b : (uint64_t)b;
    if (ua == 0 || ub == 0) {
        return 0;
    }
    uint64_t x = ua;
    uint64_t y = ub;
    while (y != 0) {
        uint64_t t = x % y;
        x = y;
        y = t;
    }
    uint64_t prod = (ua / x) * ub;
    if (prod > (uint64_t)INT64_MAX) {
        ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
    }
    return (int64_t)prod;
}

/* The integer helpers (issue #493). CPython's ints are arbitrary precision,
   so a result that does not fit an i64 raises the same OverflowError the
   `factorial` helper raises; the values that fit agree digit for digit. */
int64_t ps_math_comb(int64_t n, int64_t k) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "n must be a non-negative integer");
    }
    if (k < 0) {
        ps_raise_cstr(PS_VALUE, "k must be a non-negative integer");
    }
    if (k > n) {
        return 0;
    }
    if (k > n - k) {
        k = n - k;
    }
    __int128 acc = 1;
    for (int64_t i = 1; i <= k; i++) {
        /* The partial value is C(n-k+i, i), an integer at every step, so the
           division is exact. */
        acc = acc * (__int128)(n - k + i) / (__int128)i;
        if (acc > (__int128)INT64_MAX) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
    }
    return (int64_t)acc;
}

int64_t ps_math_perm(int64_t n, int64_t k) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "n must be a non-negative integer");
    }
    if (k < 0) {
        ps_raise_cstr(PS_VALUE, "k must be a non-negative integer");
    }
    if (k > n) {
        return 0;
    }
    __int128 acc = 1;
    for (int64_t i = 0; i < k; i++) {
        acc = acc * (__int128)(n - i);
        if (acc > (__int128)INT64_MAX) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
    }
    return (int64_t)acc;
}

int64_t ps_math_isqrt(int64_t n) {
    if (n < 0) {
        ps_raise_cstr(PS_VALUE, "isqrt() argument must be nonnegative");
    }
    if (n < 2) {
        return n;
    }
    int64_t r = (int64_t)sqrt((double)n);
    /* The double root is off by at most one for the magnitudes an i64
       reaches, so the correction loops settle on the exact floor. */
    while (r > 0 && r > n / r) {
        r--;
    }
    while (r + 1 <= n / (r + 1)) {
        r++;
    }
    return r;
}

/* The float helpers (issue #493). Each one is the libm function CPython
   calls, so the digits agree with the oracle. */
double ps_math_copysign(double x, double y) { return copysign(x, y); }

double ps_math_cbrt(double x) { return cbrt(x); }

double ps_math_erf(double x) { return erf(x); }

double ps_math_erfc(double x) { return erfc(x); }

/* The gamma family (issue #493). CPython 3.14 computes `math.gamma` and
   `math.lgamma` with its own Lanczos approximation (Modules/mathmodule.c in
   CPython 3.14), not with the platform libm: the libm tgamma and lgamma
   differ from CPython's by an ulp or two, and the oracle diff reads the
   digits. The code below is a port of that implementation (PSF License
   Agreement; see docs/reference/runtime-pack.md), so `math.gamma(0.5)`
   spells the same digits here as it does on the oracle. */
#define PS_PI 3.14159265358979323846
#define PS_LANCZOS_N 13
static const double ps_lanczos_g = 6.024680040776729583740234375;
static const double ps_lanczos_g_minus_half = 5.524680040776729583740234375;
static const double ps_lanczos_num_coeffs[PS_LANCZOS_N] = {
    23531376880.410759688572007674451636754734846804940,
    42919803642.649098768957899047001988850926355848959,
    35711959237.355668049440185451547166705960488635843,
    17921034426.037209699919755754458931112671403265390,
    6039542586.3520280050642916443072979210699388420708,
    1439720407.3117216736632230727949123939715485786772,
    248874557.86205415651146038641322942321632125127801,
    31426415.585400194380614231628318205362874684987640,
    2876370.6289353724412254090516208496135991145378768,
    186056.26539522349504029498971604569928220784236328,
    8071.6720023658162106380029022722506138218516325024,
    210.82427775157934587250973392071336271166969580291,
    2.5066282746310002701649081771338373386264310793408
};

/* The denominator is x*(x+1)*...*(x+LANCZOS_N-2). */
static const double ps_lanczos_den_coeffs[PS_LANCZOS_N] = {
    0.0, 39916800.0, 120543840.0, 150917976.0, 105258076.0, 45995730.0,
    13339535.0, 2637558.0, 357423.0, 32670.0, 1925.0, 66.0, 1.0};

/* The gamma values for the small positive integers, 1 through 22. */
#define PS_NGAMMA_INTEGRAL 23
static const double ps_gamma_integral[PS_NGAMMA_INTEGRAL] = {
    1.0, 1.0, 2.0, 6.0, 24.0, 120.0, 720.0, 5040.0, 40320.0, 362880.0,
    3628800.0, 39916800.0, 479001600.0, 6227020800.0, 87178291200.0,
    1307674368000.0, 20922789888000.0, 355687428096000.0,
    6402373705728000.0, 121645100408832000.0, 2432902008176640000.0,
    51090942171709440000.0, 1124000727777607680000.0,
};

static double ps_sinpi(double x) {
    double y = fmod(fabs(x), 2.0);
    double r;
    int n = (int)round(2.0 * y);
    switch (n) {
    case 0:
        r = sin(PS_PI * y);
        break;
    case 1:
        r = cos(PS_PI * (y - 0.5));
        break;
    case 2:
        /* Not -sin(pi*(y-1.0)): that gives -0.0 where this gives 0.0. */
        r = sin(PS_PI * (1.0 - y));
        break;
    case 3:
        r = -cos(PS_PI * (y - 1.5));
        break;
    default:
        r = sin(PS_PI * (y - 2.0));
        break;
    }
    return copysign(1.0, x) * r;
}

/* Lanczos' sum L_g(x), for positive x. The rational function is evaluated
   in 1/x for the large x, where the plain form would overflow. */
static double ps_lanczos_sum(double x) {
    double num = 0.0;
    double den = 0.0;
    if (x < 5.0) {
        for (int i = PS_LANCZOS_N; --i >= 0;) {
            num = num * x + ps_lanczos_num_coeffs[i];
            den = den * x + ps_lanczos_den_coeffs[i];
        }
    } else {
        for (int i = 0; i < PS_LANCZOS_N; i++) {
            num = num / x + ps_lanczos_num_coeffs[i];
            den = den / x + ps_lanczos_den_coeffs[i];
        }
    }
    return num / den;
}

static double ps_tgamma(double x) {
    double absx;
    double r;
    double y;
    double z;
    double sqrtpow;

    if (!isfinite(x)) {
        if (isnan(x) || x > 0.0) {
            return x;
        }
        errno = EDOM;
        return NAN;
    }
    if (x == 0.0) {
        errno = EDOM;
        return copysign(INFINITY, x);
    }
    if (x == floor(x)) {
        if (x < 0.0) {
            errno = EDOM;
            return NAN;
        }
        if (x <= (double)PS_NGAMMA_INTEGRAL) {
            return ps_gamma_integral[(int)x - 1];
        }
    }
    absx = fabs(x);
    if (absx < 1e-20) {
        r = 1.0 / x;
        if (isinf(r)) {
            errno = ERANGE;
        }
        return r;
    }
    if (absx > 200.0) {
        if (x < 0.0) {
            return 0.0 / ps_sinpi(x);
        }
        errno = ERANGE;
        return INFINITY;
    }
    y = absx + ps_lanczos_g_minus_half;
    /* The error in the sum x+g-0.5, which the correction below folds in. */
    if (absx > ps_lanczos_g_minus_half) {
        double q = y - absx;
        z = q - ps_lanczos_g_minus_half;
    } else {
        double q = y - ps_lanczos_g_minus_half;
        z = q - absx;
    }
    z = z * ps_lanczos_g / y;
    if (x < 0.0) {
        r = -PS_PI / ps_sinpi(absx) / absx * exp(y) / ps_lanczos_sum(absx);
        r -= z * r;
        if (absx < 140.0) {
            r /= pow(y, absx - 0.5);
        } else {
            sqrtpow = pow(y, absx / 2.0 - 0.25);
            r /= sqrtpow;
            r /= sqrtpow;
        }
    } else {
        r = ps_lanczos_sum(absx) / exp(y);
        r += z * r;
        if (absx < 140.0) {
            r *= pow(y, absx - 0.5);
        } else {
            sqrtpow = pow(y, absx / 2.0 - 0.25);
            r *= sqrtpow;
            r *= sqrtpow;
        }
    }
    if (isinf(r)) {
        errno = ERANGE;
    }
    return r;
}

static double ps_lgamma(double x) {
    double r;
    double absx;

    if (!isfinite(x)) {
        if (isnan(x)) {
            return x;
        }
        return INFINITY;
    }
    if (x == floor(x) && x <= 2.0) {
        if (x <= 0.0) {
            errno = EDOM;
            return INFINITY;
        }
        return 0.0;
    }
    absx = fabs(x);
    if (absx < 1e-20) {
        return -log(absx);
    }
    r = log(ps_lanczos_sum(absx)) - ps_lanczos_g;
    r += (absx - 0.5) * (log(absx + ps_lanczos_g - 0.5) - 1);
    if (x < 0.0) {
        r = log(PS_PI) - log(fabs(ps_sinpi(absx))) - log(absx) - r;
    }
    if (isinf(r)) {
        errno = ERANGE;
    }
    return r;
}

/* CPython's `math.gamma` and `math.lgamma` raise a ValueError naming the
   argument when the argument is a non-positive integer, and an OverflowError
   when the result overflows. */
static void ps_math_value_error(const char *prefix, double x) {
    char repr[64];
    snprintf(repr, sizeof repr, "%.17g", x);
    if (strpbrk(repr, ".eEnN") == NULL) {
        /* CPython's repr keeps the `.0` on a whole number. */
        size_t len = strlen(repr);
        if (len + 3 < sizeof repr) {
            repr[len] = '.';
            repr[len + 1] = '0';
            repr[len + 2] = '\0';
        }
    }
    char msg[192];
    snprintf(msg, sizeof msg, "%s, got %s", prefix, repr);
    ps_raise_cstr(PS_VALUE, msg);
}

double ps_math_gamma(double x) {
    errno = 0;
    double r = ps_tgamma(x);
    if (errno == EDOM) {
        ps_math_value_error("expected a noninteger or positive integer", x);
    }
    if (errno == ERANGE && !(fabs(r) < 1.5)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_lgamma(double x) {
    errno = 0;
    double r = ps_lgamma(x);
    if (errno == EDOM) {
        ps_math_value_error("expected a noninteger or positive integer", x);
    }
    if (errno == ERANGE && !(fabs(r) < 1.5)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

/* `math.fsum`: the exact partials sum. The partials list holds
   non-overlapping partial sums; the fold at the end rounds once, which is
   what makes `fsum([0.1, 0.2, 0.3])` spell 0.6 and `fsum([1e16, 1.0,
   -1e16])` come out 1.0. The algorithm is CPython's `msum` (Raymond
   Hettinger's recipe with Mark Dickinson's exact partials), ported from
   Modules/mathmodule.c in CPython 3.14 (PSF License Agreement; see
   docs/reference/runtime-pack.md). */
static double ps_fsum_doubles(const double *xs, int64_t n) {
    int64_t cap = 32;
    int64_t m = 0;
    double *partials = (double *)malloc((size_t)cap * sizeof(double));
    if (partials == NULL) {
        abort();
    }
    double special_sum = 0.0;
    double inf_sum = 0.0;
    for (int64_t k = 0; k < n; k++) {
        double x = xs[k];
        double xsave = x;
        int64_t i = 0;
        for (int64_t j = 0; j < m; j++) {
            double y = partials[j];
            if (fabs(x) < fabs(y)) {
                double t = x;
                x = y;
                y = t;
            }
            double hi = x + y;
            double yr = hi - x;
            double lo = y - yr;
            if (lo != 0.0) {
                partials[i++] = lo;
            }
            x = hi;
        }
        m = i;
        if (x != 0.0) {
            if (!isfinite(x)) {
                /* A non-finite partial is either an intermediate overflow or
                   a non-finite summand. */
                if (isfinite(xsave)) {
                    free(partials);
                    ps_raise_cstr(PS_OVERFLOW, "intermediate overflow in fsum");
                }
                if (isinf(xsave)) {
                    inf_sum += xsave;
                }
                special_sum += xsave;
                m = 0;
            } else {
                if (m >= cap) {
                    cap = cap * 2;
                    double *grown = (double *)realloc(partials, (size_t)cap * sizeof(double));
                    if (grown == NULL) {
                        free(partials);
                        abort();
                    }
                    partials = grown;
                }
                partials[m++] = x;
            }
        }
    }
    double result = 0.0;
    if (special_sum != 0.0) {
        if (isnan(inf_sum)) {
            free(partials);
            ps_raise_cstr(PS_VALUE, "-inf + inf in fsum");
        }
        result = special_sum;
    } else {
        double hi = 0.0;
        double lo = 0.0;
        if (m > 0) {
            hi = partials[--m];
            /* Sum the partials from the top and stop when the sum turns
               inexact. */
            while (m > 0) {
                double x = hi;
                double y = partials[--m];
                hi = x + y;
                double yr = hi - x;
                lo = y - yr;
                if (lo != 0.0) {
                    break;
                }
            }
            /* The half-even rounding across several partials: the sign of
               the last partial decides the tie. */
            if (m > 0 && ((lo < 0.0 && partials[m - 1] < 0.0) || (lo > 0.0 && partials[m - 1] > 0.0))) {
                double y = lo * 2.0;
                double x = hi + y;
                double yr = x - hi;
                if (y == yr) {
                    hi = x;
                }
            }
        }
        result = hi;
    }
    free(partials);
    return result;
}

double ps_math_fsum_f64(PsSeq *s) {
    int64_t n = ps_seq_len(s);
    if (n == 0) {
        return 0.0;
    }
    double *xs = (double *)malloc((size_t)n * sizeof(double));
    if (xs == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        double item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        xs[i] = item;
    }
    double result = ps_fsum_doubles(xs, n);
    free(xs);
    return result;
}

double ps_math_fsum_i64(PsSeq *s) {
    int64_t n = ps_seq_len(s);
    if (n == 0) {
        return 0.0;
    }
    double *xs = (double *)malloc((size_t)n * sizeof(double));
    if (xs == NULL) {
        abort();
    }
    for (int64_t i = 0; i < n; i++) {
        int64_t item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        xs[i] = (double)item;
    }
    double result = ps_fsum_doubles(xs, n);
    free(xs);
    return result;
}

/* `math.prod`: the product of the elements. An int list keeps the int type
   (an empty list is 1), a float list stays a float. */
int64_t ps_math_prod_i64(PsSeq *s) {
    int64_t acc = 1;
    int64_t n = ps_seq_len(s);
    for (int64_t i = 0; i < n; i++) {
        int64_t item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        if (__builtin_mul_overflow(acc, item, &acc)) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
    }
    return acc;
}

double ps_math_prod_f64(PsSeq *s) {
    double acc = 1.0;
    int64_t n = ps_seq_len(s);
    for (int64_t i = 0; i < n; i++) {
        double item;
        memcpy(&item, (char *)s->data + (size_t)i * (size_t)s->elem, sizeof item);
        acc = acc * item;
    }
    return acc;
}

double ps_math_sqrt(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x < 0) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    return sqrt(x);
}

double ps_math_fabs(double x) { return fabs(x); }

static double ps_finite(double x, double (*fn)(double)) {
    if (isinf(x)) {
        ps_raise_cstr(PS_VALUE, "expected a finite input");
    }
    return fn(x);
}

double ps_math_sin(double x) { return ps_finite(x, sin); }
double ps_math_cos(double x) { return ps_finite(x, cos); }
double ps_math_tan(double x) { return ps_finite(x, tan); }

double ps_math_exp(double x) {
    if (isnan(x)) {
        return x;
    }
    double r = exp(x);
    if (isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

static double ps_positive(double x, double (*fn)(double)) {
    if (isnan(x)) {
        return x;
    }
    if (!(x > 0.0)) {
        ps_raise_cstr(PS_VALUE, "expected a positive input");
    }
    return fn(x);
}

double ps_math_log(double x) { return ps_positive(x, log); }
double ps_math_log2(double x) { return ps_positive(x, log2); }
double ps_math_log10(double x) { return ps_positive(x, log10); }

/* `math.log(x, base)`: CPython divides the two natural logarithms, so the
   base form inherits the same positive-input check on both sides. */
double ps_math_log_base(double x, double base) {
    double num = ps_math_log(x);
    double den = ps_math_log(base);
    if (den == 0.0) {
        ps_raise_cstr(PS_ZERO_DIV, "division by zero");
    }
    return num / den;
}

double ps_math_hypot(double x, double y) {
    double r = hypot(x, y);
    if (isfinite(x) && isfinite(y) && isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_atan2(double y, double x) { return atan2(y, x); }

int64_t ps_math_gcd(int64_t a, int64_t b) {
    uint64_t x = a < 0 ? 0 - (uint64_t)a : (uint64_t)a;
    uint64_t y = b < 0 ? 0 - (uint64_t)b : (uint64_t)b;
    while (y != 0) {
        uint64_t t = x % y;
        x = y;
        y = t;
    }
    if (x > (uint64_t)INT64_MAX) {
        ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
    }
    return (int64_t)x;
}

int32_t ps_math_isclose(double a, double b, double rel_tol, double abs_tol) {
    if (rel_tol < 0.0 || abs_tol < 0.0) {
        ps_raise_cstr(PS_VALUE, "tolerances must be non-negative");
    }
    if (a == b) {
        return 1;
    }
    if (isinf(a) || isinf(b)) {
        return 0;
    }
    double diff = fabs(b - a);
    return (diff <= fabs(rel_tol * b) || diff <= fabs(rel_tol * a) || diff <= abs_tol) ? 1 : 0;
}

double ps_math_pow(double x, double y) {
    if (isnan(x)) {
        return pow(x, y);
    }
    if (x == 0.0 && y < 0.0 && !isnan(y)) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    if (x < 0.0 && !isnan(y)) {
        double t = trunc(y);
        if (t != y) {
            ps_raise_cstr(PS_VALUE, "math domain error");
        }
    }
    double r = pow(x, y);
    if (isfinite(x) && isfinite(y) && isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

static int64_t ps_slice_at(int64_t n, int64_t i, int64_t present, int64_t fallback) {
    if (!present) {
        return fallback;
    }
    if (i < 0) {
        if (n == 0 || i < -n) {
            return 0;
        }
        i += n;
    }
    if (i < 0) {
        return 0;
    }
    if (i > n) {
        return n;
    }
    return i;
}

static void ps_slice_bounds(
    int64_t n, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t *lo, int64_t *hi
) {
    int64_t left = ps_slice_at(n, start, has_start, 0);
    int64_t right = ps_slice_at(n, stop, has_stop, n);
    if (right < left) {
        right = left;
    }
    *lo = left;
    *hi = right;
}

static void ps_slice_step_ok(int64_t step) {
    if (step == 0) {
        ps_raise_cstr(PS_VALUE, "slice step cannot be zero");
    }
}

static int64_t ps_slice_count(int64_t lo, int64_t hi, int64_t step) {
    if (hi <= lo) {
        return 0;
    }
    int64_t span = hi - lo;
    int64_t count = span / step;
    if (span % step != 0) {
        count++;
    }
    return count;
}

/* Negative steps clamp like CPython: wrap negatives, then pin to [-1, n-1].
   Missing start defaults to n-1, missing stop to -1 (walk through index 0). */
static int64_t ps_slice_at_neg(int64_t n, int64_t i, int64_t present, int64_t fallback) {
    if (!present) {
        return fallback;
    }
    if (i < 0) {
        i += n;
    }
    if (i < 0) {
        return -1;
    }
    if (i > n - 1) {
        return n - 1;
    }
    return i;
}

static void ps_slice_bounds_neg(
    int64_t n, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t *lo, int64_t *hi
) {
    *lo = ps_slice_at_neg(n, start, has_start, n - 1);
    *hi = ps_slice_at_neg(n, stop, has_stop, -1);
}

static int64_t ps_slice_count_neg(int64_t from, int64_t to, int64_t step) {
    if (from <= to) {
        return 0;
    }
    return (from - to - 1) / (-step) + 1;
}

void ps_buf_slice(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step, PsBuf *out
) {
    /* A bytes slice counts bytes: one index is one byte, so the bounds
       arithmetic runs over n directly (no ASCII fast path, no code-point
       scan). The step-1 result is a view; a stepped slice copies the
       bytes it picks. Issue #1416. */
    ps_slice_step_ok(step);
    if (step > 0) {
        int64_t lo = 0;
        int64_t hi = 0;
        ps_slice_bounds(n, start, stop, has_start, has_stop, &lo, &hi);
        if (step == 1) {
            ps_buf_copy(out, p + lo, hi - lo);
            return;
        }
        int64_t count = ps_slice_count(lo, hi, step);
        if (count == 0) {
            ps_view(out, "", 0);
            return;
        }
        char *q = ps_str_backing((int64_t)(count));
        if (q == NULL) {
            abort();
        }
        int64_t i = lo;
        for (int64_t w = 0; w < count; w++) {
            q[w] = p[i];
            i += step;
        }
        q[count] = '\0';
        out->len = count;
        out->data = q;
        return;
    }
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds_neg(n, start, stop, has_start, has_stop, &lo, &hi);
    int64_t count = ps_slice_count_neg(lo, hi, step);
    if (count == 0) {
        ps_view(out, "", 0);
        return;
    }
    char *q = ps_str_backing((int64_t)(count));
    if (q == NULL) {
        abort();
    }
    int64_t i = lo;
    for (int64_t w = 0; w < count; w++) {
        q[w] = p[i];
        i += step;
    }
    q[count] = '\0';
    out->len = count;
    out->data = q;
}

int32_t ps_str_slice_eq(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t othern,
    const char *otherp
) {
    /* Equality of a step-1 slice without materializing the slice. The
       selected code points are contiguous in UTF-8, so after the bounds
       map to bytes the comparison is the same length+memcmp equality the
       copied form would answer. */
    int64_t lo = 0;
    int64_t hi = 0;
    int64_t at = 0;
    int64_t end = 0;
    if (ps_all_ascii(n, p)) {
        ps_slice_bounds(n, start, stop, has_start, has_stop, &lo, &hi);
        at = lo;
        end = hi;
    } else {
        int64_t chars = ps_str_nchars(n, p);
        ps_slice_bounds(chars, start, stop, has_start, has_stop, &lo, &hi);
        at = ps_str_offset(n, p, lo);
        end = hi >= chars ? n : ps_str_offset(n, p, hi);
    }
    int64_t width = end - at;
    if (width != othern) {
        return 0;
    }
    if (width == 0) {
        return 1;
    }
    return memcmp(p + at, otherp, (size_t)width) == 0;
}

void ps_str_slice(
    int64_t n, const char *p, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step, PsBuf *out
) {
    /* Slice bounds are code-point bounds. An ASCII string keeps the byte
       arithmetic (the flag makes one code point one byte); a non-ASCII
       string maps both ends through the O(n) scan once each. The step-1
       result is a backing copy; a stepped slice copies the code points it
       picks. */
    ps_slice_step_ok(step);
    if (step > 0) {
        int64_t lo = 0;
        int64_t hi = 0;
        if (ps_all_ascii(n, p)) {
            ps_slice_bounds(n, start, stop, has_start, has_stop, &lo, &hi);
            if (step == 1) {
                ps_str_copy_scan_seeded(out, p + lo, hi - lo, hi - lo);
                return;
            }
            int64_t count = ps_slice_count(lo, hi, step);
            if (count == 0) {
                ps_view(out, "", 0);
                return;
            }
            char *q = ps_str_backing((int64_t)(count));
            if (q == NULL) {
                abort();
            }
            int64_t i = lo;
            for (int64_t w = 0; w < count; w++) {
                q[w] = p[i];
                i += step;
            }
            q[count] = '\0';
            out->len = count;
            out->data = q;
            return;
        }
        int64_t chars = ps_str_nchars(n, p);
        ps_slice_bounds(chars, start, stop, has_start, has_stop, &lo, &hi);
        int64_t at = ps_str_offset(n, p, lo);
        int64_t end = hi >= chars ? n : ps_str_offset(n, p, hi);
        if (step == 1) {
            ps_str_copy_scan_seeded(out, p + at, end - at, hi - lo);
            return;
        }
        int64_t count = ps_slice_count(lo, hi, step);
        if (count == 0) {
            ps_view(out, "", 0);
            return;
        }
        PsGrow grow;
        ps_grow_init(&grow);
        int64_t i = lo;
        for (int64_t w = 0; w < count; w++) {
            int64_t off = ps_str_offset(n, p, i);
            ps_grow_add(&grow, p + off, ps_str_char_len(n, p, off));
            i += step;
        }
        ps_grow_finish_str(&grow, out);
        return;
    }
    /* Negative step: code-point indices, walked right to left. */
    int64_t chars = ps_str_nchars(n, p);
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds_neg(chars, start, stop, has_start, has_stop, &lo, &hi);
    int64_t count = ps_slice_count_neg(lo, hi, step);
    if (count == 0) {
        ps_view(out, "", 0);
        return;
    }
    PsGrow grow;
    ps_grow_init(&grow);
    int64_t i = lo;
    for (int64_t w = 0; w < count; w++) {
        int64_t off = ps_str_offset(n, p, i);
        ps_grow_add(&grow, p + off, ps_str_char_len(n, p, off));
        i += step;
    }
    ps_grow_finish_str(&grow, out);
}

PsSeq *ps_seq_slice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, int64_t step) {
    ps_slice_step_ok(step);
    int64_t lo = 0;
    int64_t hi = 0;
    if (step < 0) {
        ps_slice_bounds_neg(s->len, start, stop, has_start, has_stop, &lo, &hi);
    } else {
        ps_slice_bounds(s->len, start, stop, has_start, has_stop, &lo, &hi);
    }
    if (step == 1) {
        int64_t count = hi - lo;
        PsSeq *out = ps_seq_new_k(s->elem, count, s->cell_kind);
        if (count > 0 && s->data != NULL) {
            memcpy(out->data, (char *)s->data + (size_t)lo * (size_t)s->elem, (size_t)count * (size_t)s->elem);
            for (int64_t w = 0; w < count; w++) {
                ps_seq_cell_retain(out, (char *)out->data + (size_t)w * (size_t)s->elem);
            }
        }
        return out;
    }
    int64_t count = step < 0 ? ps_slice_count_neg(lo, hi, step) : ps_slice_count(lo, hi, step);
    PsSeq *out = ps_seq_new_k(s->elem, count, s->cell_kind);
    if (count > 0 && s->data != NULL) {
        int64_t i = lo;
        for (int64_t w = 0; w < count; w++) {
            void *out_cell = (char *)out->data + (size_t)w * (size_t)s->elem;
            memcpy(out_cell, (char *)s->data + (size_t)i * (size_t)s->elem, (size_t)s->elem);
            ps_seq_cell_retain(out, out_cell);
            i += step;
        }
    }
    return out;
}

/* `xs[a:b] = items` with the step-1 bounds of ps_seq_slice. Grows through the
same capacity policy as ps_seq_push, then shifts the tail once. */
void ps_seq_splice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, PsSeq *items) {
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds(s->len, start, stop, has_start, has_stop, &lo, &hi);
    if (items->elem != s->elem) {
        ps_raise_code(PS_VALUE);
    }
    int64_t drop = hi - lo;
    int64_t add = items->len;
    int64_t len = s->len - drop + add;
    if (len > s->cap) {
        int64_t cap = s->cap == 0 ? 4 : s->cap;
        while (cap < len) {
            cap *= 2;
        }
        if ((uint64_t)cap > UINT64_MAX / (uint64_t)s->elem) {
            ps_raise_code(PS_OVERFLOW);
        }
        void *data = realloc(s->data, (size_t)cap * (size_t)s->elem);
        if (data == NULL) {
            abort();
        }
        s->data = data;
        s->cap = cap;
    }
    /* Acquire the incoming member references before any old cell can end:
       the insertion source can share objects with the dropped window (or be
       the same sequence). The raw self-splice snapshot below is still needed
       because the memmove can overwrite the cells the copy reads. */
    int counted = s->elem == (int64_t)sizeof(PsBuf);
    if (counted) {
        for (int64_t w = 0; w < add; w++) {
            ps_seq_cell_retain(items, (char *)items->data + (size_t)w * (size_t)items->elem);
        }
    }
    char **dropped = NULL;
    if (counted && drop > 0) {
        dropped = malloc((size_t)drop * sizeof(char *));
        if (dropped == NULL) {
            abort();
        }
        for (int64_t w = 0; w < drop; w++) {
            PsBuf *cell = (PsBuf *)((char *)s->data + (size_t)(lo + w) * (size_t)s->elem);
            dropped[w] = (char *)cell->data;
        }
    }
    /* `xs[a:b] = xs` reads its own cells; snapshot them before the shift. */
    void *src = items->data;
    void *held = NULL;
    if (items == s && add > 0) {
        held = malloc((size_t)add * (size_t)s->elem);
        if (held == NULL) {
            abort();
        }
        memcpy(held, items->data, (size_t)add * (size_t)s->elem);
        src = held;
    }
    /* A same-length replacement leaves the tail exactly where it sits:
       the memmove would copy it onto itself, so the splice of a window
       inside a long list costs the window, not the list (issue #1947). */
    if (drop != add) {
        memmove(
            (char *)s->data + (size_t)(lo + add) * (size_t)s->elem,
            (char *)s->data + (size_t)hi * (size_t)s->elem,
            (size_t)(s->len - hi) * (size_t)s->elem
        );
    }
    if (add > 0) {
        memcpy((char *)s->data + (size_t)lo * (size_t)s->elem, src, (size_t)add * (size_t)s->elem);
    }
    s->len = len;
    free(held);
    if (dropped != NULL) {
        for (int64_t w = 0; w < drop; w++) {
            ps_rt_str_release(dropped[w]);
        }
        free(dropped);
    }
    ps_seq_index_invalidate(s);
}

void ps_seq_fill_splice(PsSeq *s, int64_t start, int64_t stop, int64_t has_start, int64_t has_stop, void *cell, int64_t count) {
    /* `xs[a:b] = [v] * k` without materializing the multiply: the splice
       semantics of ps_seq_splice with the source generated in place. List
       multiply shallow-copies the same object into every slot, so filling
       the cell bytes into each slot is exactly the materialized behavior
       (issue #2059). */
    int64_t lo = 0;
    int64_t hi = 0;
    ps_slice_bounds(s->len, start, stop, has_start, has_stop, &lo, &hi);
    int64_t add = count > 0 ? count : 0;
    int64_t drop = hi - lo;
    int64_t len = s->len - drop + add;
    if (len > s->cap) {
        int64_t cap = s->cap == 0 ? 4 : s->cap;
        while (cap < len) {
            cap *= 2;
        }
        if ((uint64_t)cap > UINT64_MAX / (uint64_t)s->elem) {
            ps_raise_code(PS_OVERFLOW);
        }
        void *data = realloc(s->data, (size_t)cap * (size_t)s->elem);
        if (data == NULL) {
            abort();
        }
        s->data = data;
        s->cap = cap;
    }
    int counted = s->elem == (int64_t)sizeof(PsBuf);
    if (counted) {
        for (int64_t w = 0; w < add; w++) {
            ps_rt_str_retain((char *)((PsBuf *)cell)->data);
        }
    }
    char **dropped = NULL;
    if (counted && drop > 0) {
        dropped = malloc((size_t)drop * sizeof(char *));
        if (dropped == NULL) {
            abort();
        }
        for (int64_t w = 0; w < drop; w++) {
            PsBuf *old_cell = (PsBuf *)((char *)s->data + (size_t)(lo + w) * (size_t)s->elem);
            dropped[w] = (char *)old_cell->data;
        }
    }
    if (drop != add) {
        memmove(
            (char *)s->data + (size_t)(lo + add) * (size_t)s->elem,
            (char *)s->data + (size_t)hi * (size_t)s->elem,
            (size_t)(s->len - hi) * (size_t)s->elem
        );
    }
    if (add > 0) {
        char *dst = (char *)s->data + (size_t)lo * (size_t)s->elem;
        memcpy(dst, cell, (size_t)s->elem);
        /* Exponential fill: one element is in place, so double it - log2(add)
           copies of growing size instead of add fixed-cost memcpy calls. The
           copy never overlaps: chunk is at most the already-filled length. */
        int64_t copied = 1;
        while (copied < add) {
            int64_t chunk = copied < add - copied ? copied : add - copied;
            memcpy(dst + (size_t)copied * (size_t)s->elem, dst, (size_t)chunk * (size_t)s->elem);
            copied += chunk;
        }
    }
    s->len = len;
    if (dropped != NULL) {
        for (int64_t w = 0; w < drop; w++) {
            ps_rt_str_release(dropped[w]);
        }
        free(dropped);
    }
    ps_seq_index_invalidate(s);
}

static int ps_ascii_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r' || c == '\v' || c == '\f';
}

static int ps_text_space(unsigned char c) { return ps_space(c) || c == 0x85 || c == 0xa0; }

static void ps_push_view(PsSeq *seq, const char *p, int64_t n) {
    PsBuf piece;
    ps_buf_copy(&piece, p, n);
    ps_seq_push(seq, &piece);
}

PsSeq *ps_str_chars(int64_t n, const char *p) {
    /* `list(s)`: materialize every code point as its one-character str in
       one pass. The sequence is pre-sized, so the expansion pays no append
       growth or iterator shell; every cell is fresh backing owned by the
       result, matching the comprehension spelling exactly. */
    int ascii = ps_all_ascii(n, p);
    int64_t count = ascii ? n : ps_str_nchars(n, p);
    PsSeq *out = ps_seq_new_k((int64_t)sizeof(PsBuf), count, 1);
    if (count == 0) {
        return out;
    }
    PsBuf *cells = (PsBuf *)out->data;
    if (ascii) {
        for (int64_t i = 0; i < count; i++) {
            ps_buf_copy(&cells[i], p + i, 1);
        }
        return out;
    }
    int64_t at = 0;
    for (int64_t i = 0; i < count; i++) {
        int64_t width = ps_str_char_len(n, p, at);
        ps_buf_copy(&cells[i], p + at, width);
        at += width;
    }
    return out;
}

PsSeq *ps_str_split(int64_t n, const char *p, int64_t sn, const char *sp, int64_t mode) {
    /* The members are fresh copies owned by their cells (ps_push_view moves
       a ps_buf_copy product into the sequence), so the result carries the
       str cell kind: the teardown walk releases each member exactly once. */
    PsSeq *seq = ps_seq_new_k(sizeof(PsBuf), 0, 1);

    if (mode == 0 && sn == 0) {
        ps_raise_cstr(PS_VALUE, "empty separator");
    }
    if (mode != 0) {
        int64_t i = 0;
        while (i < n) {
            unsigned char c = (unsigned char)p[i];
            int space = mode == 2 ? ps_ascii_space(c) : ps_text_space(c);
            if (space) {
                i++;
                continue;
            }
            int64_t j = i + 1;
            while (j < n) {
                unsigned char d = (unsigned char)p[j];
                int gap = mode == 2 ? ps_ascii_space(d) : ps_text_space(d);
                if (gap) {
                    break;
                }
                j++;
            }
            ps_push_view(seq, p + i, j - i);
            i = j;
        }
        return seq;
    }
    {
        int64_t bound = n / sn + 1;
        int64_t *positions = (int64_t *)malloc((size_t)(bound + 1) * sizeof(int64_t));
        int64_t count;
        int64_t prev = 0;
        if (positions == NULL) {
            abort();
        }
        count = ps_scan_positions_c(p, n, sn, sp, positions, bound);
        for (int64_t k = 0; k < count; k++) {
            int64_t pos = positions[k];
            ps_push_view(seq, p + prev, pos - prev);
            prev = pos + sn;
        }
        ps_push_view(seq, p + prev, n - prev);
        free(positions);
    }
    return seq;
}

void ps_str_join(int64_t n, const char *sep, PsSeq *parts, PsBuf *out) {
    if (parts->elem != (int64_t)sizeof(PsBuf)) {
        ps_raise_cstr(PS_VALUE, "join takes a list of str or bytes");
    }
    if (parts->len == 0) {
        ps_buf_copy(out, "", 0);
        return;
    }
    int64_t total = 0;
    for (int64_t i = 0; i < parts->len; i++) {
        PsBuf piece;
        memcpy(&piece, (char *)parts->data + (size_t)i * sizeof(PsBuf), sizeof(PsBuf));
        if (i > 0) {
            if (n < 0 || total > INT64_MAX - n) {
                ps_raise_code(PS_OVERFLOW);
            }
            total += n;
        }
        if (piece.len < 0 || total > INT64_MAX - piece.len) {
            ps_raise_code(PS_OVERFLOW);
        }
        total += piece.len;
    }
    char *q = ps_str_backing((int64_t)(total));
    if (q == NULL) {
        abort();
    }
    char *w = q;
    for (int64_t i = 0; i < parts->len; i++) {
        PsBuf piece;
        memcpy(&piece, (char *)parts->data + (size_t)i * sizeof(PsBuf), sizeof(PsBuf));
        if (i > 0 && n > 0) {
            memcpy(w, sep, (size_t)n);
            w += n;
        }
        if (piece.len > 0) {
            memcpy(w, piece.data, (size_t)piece.len);
            w += piece.len;
        }
    }
    *w = '\0';
    out->len = total;
    out->data = q;
}

/* ascii encode is the latin-1 walk with the boundary at U+007F: the
   strict raise names the character, the code-point position and the
   range, the way CPython does. */
void ps_ascii_encode(int64_t n, const char *p, PsBuf *out) {
    int64_t pos = 0;
    int64_t at = 0;
    while (at < n) {
        unsigned char c = (unsigned char)p[at];
        unsigned int cp = c;
        int w = 1;
        if (c >= 0x80) {
            w = ps_utf8_len(c);
            cp = (unsigned int)(c & (w == 2 ? 0x1F : w == 3 ? 0x0F : 0x07));
            for (int k = 1; k < w && at + k < n; k++) {
                cp = (cp << 6) | (unsigned int)((unsigned char)p[at + k] & 0x3F);
            }
        }
        if (cp > 0x7F) {
            char msg[128];
            if (cp < 0x100) {
                snprintf(msg, sizeof msg, "'ascii' codec can't encode character '\\x%02x' in position %lld: ordinal not in range(128)", cp, (long long)pos);
            } else if (cp < 0x10000) {
                snprintf(msg, sizeof msg, "'ascii' codec can't encode character '\\u%04x' in position %lld: ordinal not in range(128)", cp, (long long)pos);
            } else {
                snprintf(msg, sizeof msg, "'ascii' codec can't encode character '\\U%08x' in position %lld: ordinal not in range(128)", cp, (long long)pos);
            }
            ps_raise_cstr(PS_UNICODEENCODE, msg);
        }
        pos++;
        at += w;
    }
    ps_buf_copy(out, p, n);
}

/* ascii decode copies the bytes when every one is ASCII; a high byte
   raises with the byte, the position and the range, CPython's words. */
void ps_ascii_decode(int64_t n, const char *p, PsBuf *out) {
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c >= 0x80) {
            char msg[96];
            snprintf(msg, sizeof msg, "'ascii' codec can't decode byte 0x%02x in position %lld: ordinal not in range(128)", (unsigned)c, (long long)i);
            ps_raise_cstr(PS_UNICODEDECODE, msg);
        }
    }
    ps_buf_copy(out, p, n);
}

void ps_utf8_encode(int64_t n, const char *p, PsBuf *out) {
    /* encode("utf-8"): the buffer holds code points as UTF-8 already, so
       this is a copy. The name is kept for the emitter's ABI stability; the
       Latin-1 lifting the old two-byte body did is gone with the model. */
    ps_buf_copy(out, p, n);
}

void ps_utf8_decode(int64_t n, const char *p, PsBuf *out) {
    /* decode("utf-8") over raw bytes: one to four byte sequences, with
       CPython's rejections (surrogates, overlongs, above U+10FFFF,
       continuation or truncated tails) as ValueError-family raises. The
       valid result is the bytes themselves, so validation is the work. */
    int64_t i = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x80) {
            i++;
            continue;
        }
        unsigned int cp;
        int w;
        if ((c & 0xE0) == 0xC0) {
            w = 2;
            cp = (unsigned int)(c & 0x1F);
        } else if ((c & 0xF0) == 0xE0) {
            w = 3;
            cp = (unsigned int)(c & 0x0F);
        } else if ((c & 0xF8) == 0xF0) {
            w = 4;
            cp = (unsigned int)(c & 0x07);
        } else {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid continuation byte");
        }
        if (i + w > n) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: unexpected end of data");
        }
        for (int k = 1; k < w; k++) {
            unsigned char cc = (unsigned char)p[i + k];
            if ((cc & 0xC0) != 0x80) {
                ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid continuation byte");
            }
            cp = (cp << 6) | (unsigned int)(cc & 0x3F);
        }
        if (w == 2 && cp < 0x80) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid start byte");
        }
        if (w == 3 && cp < 0x800) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid start byte");
        }
        if (w == 4 && cp < 0x10000) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: invalid start byte");
        }
        if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) {
            ps_raise_cstr(PS_UNICODEDECODE, "'utf-8' codec can't decode byte in position: code point out of range");
        }
        i += w;
    }
    ps_buf_copy(out, p, n);
}

/* The first byte offset at which `p` stops being strict UTF-8, or -1 when
   all `n` bytes are valid. `*why` names CPython's reason for the first bad
   sequence. The text I/O boundaries (stdin, text files, argv, the
   environment) call this: the OS hands over bytes, and a str holds only
   valid code points, so a bad sequence is a named UnicodeDecodeError, never
   a silent replacement (the S6 surrogate policy, decision D88). */
int64_t ps_utf8_first_error(int64_t n, const char *p, const char **why) {
    int64_t i = 0;
    while (i < n) {
        unsigned char c = (unsigned char)p[i];
        int w;
        unsigned int cp;
        unsigned char lo = 0x80;
        unsigned char hi = 0xBF;
        if (c < 0x80) {
            i++;
            continue;
        }
        if (c >= 0xC2 && c <= 0xDF) {
            w = 2;
            cp = c & 0x1F;
        } else if (c >= 0xE0 && c <= 0xEF) {
            w = 3;
            cp = c & 0x0F;
            if (c == 0xE0) {
                lo = 0xA0;
            } else if (c == 0xED) {
                hi = 0x9F;
            }
        } else if (c >= 0xF0 && c <= 0xF4) {
            w = 4;
            cp = c & 0x07;
            if (c == 0xF0) {
                lo = 0x90;
            } else if (c == 0xF4) {
                hi = 0x8F;
            }
        } else {
            *why = "invalid start byte";
            return i;
        }
        for (int k = 1; k < w; k++) {
            if (i + k >= n) {
                *why = "unexpected end of data";
                return i;
            }
            unsigned char cc = (unsigned char)p[i + k];
            if (cc < (k == 1 ? lo : 0x80) || cc > (k == 1 ? hi : 0xBF)) {
                *why = "invalid continuation byte";
                return i;
            }
            cp = (cp << 6) | (cc & 0x3F);
        }
        (void)cp;
        i += w;
    }
    return -1;
}

/* Raise UnicodeDecodeError when `p` is not strict UTF-8. `what` names the
   source in the message tail (`sys.argv[1]`, `os.environ['HOME']`); NULL
   leaves the CPython wording unchanged. */
void ps_utf8_require(int64_t n, const char *p, const char *what) {
    const char *why = NULL;
    int64_t at = ps_utf8_first_error(n, p, &why);
    if (at < 0) {
        return;
    }
    char msg[256];
    if (what != NULL) {
        snprintf(msg, sizeof msg, "'utf-8' codec can't decode byte 0x%02x in position %lld: %s (%s)",
                 (unsigned)(unsigned char)p[at], (long long)at, why, what);
    } else {
        snprintf(msg, sizeof msg, "'utf-8' codec can't decode byte 0x%02x in position %lld: %s",
                 (unsigned)(unsigned char)p[at], (long long)at, why);
    }
    ps_raise_cstr(PS_UNICODEDECODE, msg);
}

void ps_latin1_encode(int64_t n, const char *p, PsBuf *out) {
    /* encode("latin-1") is one byte per code point, not the UTF-8 form:
       the walk re-decodes the buffer and emits the low byte, and a code
       point above U+00FF raises with CPython's own words - the character,
       the code-point position and the range reminder. */
    char *q = ps_str_backing((int64_t)(n));
    if (q == NULL) {
        abort();
    }
    int64_t total = 0;
    int64_t pos = 0;
    int64_t at = 0;
    while (at < n) {
        unsigned char c = (unsigned char)p[at];
        unsigned int cp = c;
        int w = 1;
        if (c >= 0x80) {
            w = ps_utf8_len(c);
            cp = (unsigned int)(c & (w == 2 ? 0x1F : w == 3 ? 0x0F : 0x07));
            for (int k = 1; k < w && at + k < n; k++) {
                cp = (cp << 6) | (unsigned int)((unsigned char)p[at + k] & 0x3F);
            }
        }
        if (cp > 0xFF) {
            char msg[128];
            if (cp < 0x10000) {
                snprintf(msg, sizeof msg, "'latin-1' codec can't encode character '\\u%04x' in position %lld: ordinal not in range(256)", cp, (long long)pos);
            } else {
                snprintf(msg, sizeof msg, "'latin-1' codec can't encode character '\\U%08x' in position %lld: ordinal not in range(256)", cp, (long long)pos);
            }
            ps_raise_cstr(PS_UNICODEENCODE, msg);
        }
        q[total++] = (char)cp;
        pos++;
        at += w;
    }
    q[total] = '\0';
    out->len = total;
    out->data = q;
}
void ps_latin1_decode(int64_t n, const char *p, PsBuf *out) {
    /* decode("latin-1"): every byte becomes the code point of the same
       value, so the UTF-8 encoding of the result is the bytes lifted
       through the two/three-byte forms. */
    PsGrow grow;
    ps_grow_init(&grow);
    for (int64_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)p[i];
        if (c < 0x80) {
            ps_grow_byte(&grow, c);
        } else {
            ps_grow_byte(&grow, (unsigned char)(0xC0 | (c >> 6)));
            ps_grow_byte(&grow, (unsigned char)(0x80 | (c & 0x3F)));
        }
    }
    ps_grow_finish_str(&grow, out);
}

void ps_i64_str(int64_t v, PsBuf *out) {
    char tmp[32];
    int wrote = snprintf(tmp, sizeof tmp, "%lld", (long long)v);
    if (wrote < 0) {
        ps_raise_cstr(PS_VALUE, "int to str failed");
    }
    ps_buf_copy(out, tmp, wrote);
}

static void ps_normalize_exp(char *tmp) {
    char *exp = strchr(tmp, 'e');
    if (exp == NULL) {
        exp = strchr(tmp, 'E');
    }
    if (exp == NULL) {
        return;
    }
    *exp = 'e';
    char *digits = exp + 1;
    int sign = 1;
    if (*digits == '+') {
        digits++;
    } else if (*digits == '-') {
        sign = -1;
        digits++;
    }
    int value = 0;
    while (*digits >= '0' && *digits <= '9') {
        value = value * 10 + (*digits - '0');
        digits++;
    }
    snprintf(exp, 8, "e%c%02d", sign < 0 ? '-' : '+', value);
}

void ps_f64_str(double v, PsBuf *out) {
    char tmp[128];
    if (isnan(v)) {
        ps_buf_copy(out, "nan", 3);
        return;
    }
    if (isinf(v)) {
        ps_buf_copy(out, signbit(v) ? "-inf" : "inf", signbit(v) ? 4 : 3);
        return;
    }
    if (v == 0.0) {
        ps_buf_copy(out, signbit(v) ? "-0.0" : "0.0", signbit(v) ? 4 : 3);
        return;
    }
    int prec = 1;
    for (; prec <= 17; prec++) {
        snprintf(tmp, sizeof tmp, "%.*g", prec, v);
        char *end = NULL;
        double back = strtod(tmp, &end);
        if (end != tmp && end != NULL && *end == '\0' && back == v) {
            break;
        }
    }
    int has_dot = 0;
    int has_exp = 0;
    for (char *cursor = tmp; *cursor != '\0'; cursor++) {
        if (*cursor == '.') {
            has_dot = 1;
        }
        if (*cursor == 'e' || *cursor == 'E') {
            has_exp = 1;
        }
    }
    if (!has_dot && !has_exp) {
        size_t len = strlen(tmp);
        if (len + 3 < sizeof tmp) {
            tmp[len] = '.';
            tmp[len + 1] = '0';
            tmp[len + 2] = '\0';
        }
    }
    if (has_exp) {
        /* CPython's repr keeps the fixed notation while the exponent sits
           in [-4, 16): `10.0` is `10.0`, `1e+16` stays scientific. Re-render
           the same significant digits in the plain form. */
        int expval = 0;
        int seen_e = 0;
        int expneg = 0;
        for (char *cursor = tmp; *cursor != '\0'; cursor++) {
            if (*cursor == 'e' || *cursor == 'E') {
                seen_e = 1;
                expneg = *(cursor + 1) == '-';
                cursor++;
                expval = 0;
                continue;
            }
            if (seen_e && *cursor >= '0' && *cursor <= '9') {
                expval = expval * 10 + (*cursor - '0');
            }
        }
        if (expneg) {
            expval = -expval;
        }
        if (expval >= -4 && expval < 16) {
            int frac = prec - 1 - expval;
            if (frac < 0) {
                frac = 0;
            }
            snprintf(tmp, sizeof tmp, "%.*f", frac, v);
            if (strchr(tmp, '.') == NULL && strlen(tmp) + 2 < sizeof tmp) {
                size_t len = strlen(tmp);
                tmp[len] = '.';
                tmp[len + 1] = '0';
                tmp[len + 2] = '\0';
            }
        } else {
            ps_normalize_exp(tmp);
        }
    }
    ps_buf_copy(out, tmp, (int64_t)strlen(tmp));
}

static int64_t ps_seq_i64(PsSeq *s, int64_t index) {
    int64_t value = 0;
    memcpy(&value, (char *)s->data + (size_t)index * (size_t)s->elem, sizeof(int64_t));
    return value;
}

int64_t ps_bisect_left(PsSeq *s, int64_t key) {
    if (s->elem != (int64_t)sizeof(int64_t)) {
        ps_raise_cstr(PS_VALUE, "bisect takes a list of int");
    }
    int64_t lo = 0;
    int64_t hi = s->len;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_seq_i64(s, mid) < key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return lo;
}

int64_t ps_bisect_right(PsSeq *s, int64_t key) {
    if (s->elem != (int64_t)sizeof(int64_t)) {
        ps_raise_cstr(PS_VALUE, "bisect takes a list of int");
    }
    int64_t lo = 0;
    int64_t hi = s->len;
    while (lo < hi) {
        int64_t mid = lo + (hi - lo) / 2;
        if (ps_seq_i64(s, mid) <= key) {
            lo = mid + 1;
        } else {
            hi = mid;
        }
    }
    return lo;
}

/* The issue #493 math tail. The scalar rows keep CPython 3.14's edge
   behavior from Modules/mathmodule.c; dist and sumprod take the two list
   arguments the lowerer passes as PsSeq pointers. */

double ps_math_ulp(double x) {
    if (isnan(x)) {
        return x;
    }
    x = fabs(x);
    if (isinf(x)) {
        return x;
    }
    double x2 = nextafter(x, INFINITY);
    if (isinf(x2)) {
        x2 = nextafter(x, -INFINITY);
        return x - x2;
    }
    return x2 - x;
}

double ps_math_nextafter(double x, double y) { return nextafter(x, y); }

double ps_math_modf_first(double x) {
    if (isinf(x) || isnan(x)) {
        return isnan(x) ? x : copysign(0.0, x);
    }
    double whole;
    return modf(x, &whole);
}

double ps_math_modf_second(double x) {
    if (isinf(x) || isnan(x)) {
        return x;
    }
    double whole;
    (void)modf(x, &whole);
    return whole;
}

double ps_math_frexp_first(double x) {
    if (!isfinite(x) || x == 0.0) {
        return x;
    }
    int e;
    return frexp(x, &e);
}

int64_t ps_math_frexp_second(double x) {
    if (!isfinite(x) || x == 0.0) {
        return 0;
    }
    int e;
    (void)frexp(x, &e);
    return e;
}

double ps_math_ldexp(double x, int64_t exp) {
    if (x == 0.0 || !isfinite(x)) {
        return x;
    }
    if (exp > INT_MAX) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    if (exp < INT_MIN) {
        return copysign(0.0, x);
    }
    double r = ldexp(x, (int)exp);
    if (isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_expm1(double x) {
    if (isnan(x)) {
        return x;
    }
    double r = expm1(x);
    if (isinf(r)) {
        ps_raise_cstr(PS_OVERFLOW, "math range error");
    }
    return r;
}

double ps_math_log1p(double x) {
    if (isnan(x)) {
        return x;
    }
    if (x <= -1.0) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    double r = log1p(x);
    if (isnan(r)) {
        ps_raise_cstr(PS_VALUE, "math domain error");
    }
    return r;
}

double ps_math_fma(double x, double y, double z) {
    double r = fma(x, y, z);
    if (isnan(r) && !isnan(x) && !isnan(y) && !isnan(z)) {
        ps_raise_cstr(PS_VALUE, "invalid operation in fma");
    }
    if (isinf(r) && isfinite(x) && isfinite(y) && isfinite(z)) {
        ps_raise_cstr(PS_OVERFLOW, "overflow in fma");
    }
    return r;
}

/* The extended-precision pieces CPython's math.dist and math.sumprod use.
   DoubleLength and TripleLength follow the Ogita/Rump/Oishi algorithms in
   Modules/mathmodule.c; dl_mul relies on the C99 fma contract. */

typedef struct {
    double hi;
    double lo;
} PsDoubleLength;

typedef struct {
    double hi;
    double lo;
    double tiny;
} PsTripleLength;

static PsDoubleLength ps_dl_fast_sum(double a, double b) {
    double x = a + b;
    double y = (a - x) + b;
    return (PsDoubleLength){x, y};
}

static PsDoubleLength ps_dl_sum(double a, double b) {
    double x = a + b;
    double z = x - a;
    double y = (a - (x - z)) + (b - z);
    return (PsDoubleLength){x, y};
}

static PsDoubleLength ps_dl_mul(double x, double y) {
    double z = x * y;
    double zz = fma(x, y, -z);
    return (PsDoubleLength){z, zz};
}

static PsTripleLength ps_tl_fma(double x, double y, PsTripleLength total) {
    PsDoubleLength pr = ps_dl_mul(x, y);
    PsDoubleLength sm = ps_dl_sum(total.hi, pr.hi);
    PsDoubleLength r1 = ps_dl_sum(total.lo, pr.lo);
    PsDoubleLength r2 = ps_dl_sum(r1.hi, sm.lo);
    return (PsTripleLength){sm.hi, r2.hi, total.tiny + r1.lo + r2.lo};
}

static double ps_tl_to_d(PsTripleLength total) {
    PsDoubleLength last = ps_dl_sum(total.lo, total.hi);
    return total.tiny + last.lo + last.hi;
}

static double ps_vector_norm(int64_t n, double *vec, double max, int found_nan) {
    if (isinf(max)) {
        return max;
    }
    if (found_nan) {
        return NAN;
    }
    if (max == 0.0 || n <= 1) {
        return max;
    }
    int max_e;
    (void)frexp(max, &max_e);
    if (max_e < -1023) {
        for (int64_t i = 0; i < n; i++) {
            vec[i] /= DBL_MIN;
        }
        return DBL_MIN * ps_vector_norm(n, vec, max / DBL_MIN, found_nan);
    }
    double scale = ldexp(1.0, -max_e);
    double csum = 1.0;
    double frac1 = 0.0;
    double frac2 = 0.0;
    for (int64_t i = 0; i < n; i++) {
        double x = vec[i] * scale;
        PsDoubleLength pr = ps_dl_mul(x, x);
        PsDoubleLength sm = ps_dl_fast_sum(csum, pr.hi);
        csum = sm.hi;
        frac1 += pr.lo;
        frac2 += sm.lo;
    }
    double h = sqrt(csum - 1.0 + (frac1 + frac2));
    PsDoubleLength pr = ps_dl_mul(-h, h);
    PsDoubleLength sm = ps_dl_fast_sum(csum, pr.hi);
    csum = sm.hi;
    frac1 += pr.lo;
    frac2 += sm.lo;
    double x = csum - 1.0 + (frac1 + frac2);
    h += x / (2.0 * h);
    return h / scale;
}

static void ps_seq_f64_at(PsSeq *s, int64_t index, double *out) {
    memcpy(out, (char *)s->data + (size_t)index * (size_t)s->elem, sizeof *out);
}

double ps_math_dist_f64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "both points must have the same number of dimensions");
    }
    if (n == 0) {
        return 0.0;
    }
    double *diffs = (double *)malloc((size_t)n * sizeof(double));
    if (diffs == NULL) {
        abort();
    }
    double max = 0.0;
    int found_nan = 0;
    for (int64_t i = 0; i < n; i++) {
        double px;
        double qx;
        ps_seq_f64_at(p, i, &px);
        ps_seq_f64_at(q, i, &qx);
        double x = fabs(px - qx);
        diffs[i] = x;
        found_nan |= (int)isnan(x);
        if (x > max) {
            max = x;
        }
    }
    double result = ps_vector_norm(n, diffs, max, found_nan);
    free(diffs);
    return result;
}

double ps_math_dist_i64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "both points must have the same number of dimensions");
    }
    if (n == 0) {
        return 0.0;
    }
    double *diffs = (double *)malloc((size_t)n * sizeof(double));
    if (diffs == NULL) {
        abort();
    }
    double max = 0.0;
    int found_nan = 0;
    for (int64_t i = 0; i < n; i++) {
        int64_t px;
        int64_t qx;
        memcpy(&px, (char *)p->data + (size_t)i * (size_t)p->elem, sizeof px);
        memcpy(&qx, (char *)q->data + (size_t)i * (size_t)q->elem, sizeof qx);
        double x = fabs((double)px - (double)qx);
        diffs[i] = x;
        if (x > max) {
            max = x;
        }
    }
    double result = ps_vector_norm(n, diffs, max, found_nan);
    free(diffs);
    return result;
}

int64_t ps_math_sumprod_i64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "Inputs are not the same length");
    }
    int64_t total = 0;
    for (int64_t i = 0; i < n; i++) {
        int64_t pi;
        int64_t qi;
        memcpy(&pi, (char *)p->data + (size_t)i * (size_t)p->elem, sizeof pi);
        memcpy(&qi, (char *)q->data + (size_t)i * (size_t)q->elem, sizeof qi);
        int64_t prod;
        int64_t step;
        if (__builtin_mul_overflow(pi, qi, &prod) || __builtin_add_overflow(total, prod, &step)) {
            ps_raise_cstr(PS_OVERFLOW, "Python int too large to convert to C long");
        }
        total = step;
    }
    return total;
}

double ps_math_sumprod_f64(PsSeq *p, PsSeq *q) {
    int64_t n = ps_seq_len(p);
    if (n != ps_seq_len(q)) {
        ps_raise_cstr(PS_VALUE, "Inputs are not the same length");
    }
    PsTripleLength total = {0.0, 0.0, 0.0};
    for (int64_t i = 0; i < n; i++) {
        double pi;
        double qi;
        ps_seq_f64_at(p, i, &pi);
        ps_seq_f64_at(q, i, &qi);
        total = ps_tl_fma(pi, qi, total);
    }
    return ps_tl_to_d(total);
}

int ps_rc_threads_live = 0;

void ps_rc_note_thread(void) {
    __atomic_store_n(&ps_rc_threads_live, 1, __ATOMIC_RELEASE);
}

/* The emitted-program entry points of the counting pair (stage 2 of #2337):
   the inline pair in ps_rc.h serves the runtime translation units, while the
   compiled program needs extern symbols to call. The wrappers keep the
   emitted reference surface two symbols wide. */
void ps_rt_str_retain(char *data) {
    if (data != NULL) {
        uint64_t *word = (uint64_t *)(data - 8);
        uint64_t rc = *word;
        if (!ps_rc_is_immortal(rc)) {
            uint32_t layout = ps_rc_layout(rc);
            uint32_t count = ps_rc_count(rc);
            if ((layout != 1 && layout != 8) || count == 0 || count > 1000000) {
                (void)write(2, "retain of non-backing memory\n", 29);
                abort();
            }
        }
    }
    ps_str_retain(data);
}

void ps_rt_str_release(char *data) {
    if (data != NULL) {
        uint64_t *word = (uint64_t *)(data - 8);
        uint64_t rc = *word;
        if (!ps_rc_is_immortal(rc)) {
            uint32_t layout = ps_rc_layout(rc);
            uint32_t count = ps_rc_count(rc);
            /* Debug canary while the escape audit completes: a release of
               memory that was never backing-shaped reads garbage bits. */
            if ((layout != 1 && layout != 8) || count == 0 || count > 1000000) {
                (void)write(2, "release of non-backing memory\n", 29);
                abort();
            }
        }
    }
    ps_str_release(data);
}
