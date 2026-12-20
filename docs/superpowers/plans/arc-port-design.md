# ARC port design — memory management for 0.13.0

The blocking design document of the memory-first rearchitecture (epic
[#2337](https://github.com/sigilco/pyscriptc/issues/2337); this doc is
[#2327](https://github.com/sigilco/pyscriptc/issues/2327)). Reviewed before
any emitter surgery. Stage 1 ([#2328](https://github.com/sigilco/pyscriptc/issues/2328))
implements section 1 and 3; stage 2 ([#2329](https://github.com/sigilco/pyscriptc/issues/2329))
implements section 5 str-first; stage 3 ([#2330](https://github.com/sigilco/pyscriptc/issues/2330))
generalizes; stage 4 ([#2331](https://github.com/sigilco/pyscriptc/issues/2331)) adds cycles.

Ground rules carried from the program: scriptc is reference-not-spec —
Python semantics win wherever the two disagree; adopt implementations, not
abstractions; every probe byte-identical or a reviewed ledger entry; each
stage lands shippable on master.

The measured foundation is the [#1861](https://github.com/sigilco/pyscriptc/issues/1861)
spike: leak-tolerant allocation leaks ~887 MB/s on an ordinary
text-transform shape; ARC is 65–78% *faster* than leaking on
allocation-heavy shapes (freed memory is cache-hot; the leaking heap faults
cold pages) and worst-case 0.3–2.8% overhead on the dense-copy shape with
non-atomic counts. This doc prices the one number the spike left open —
what threading does to that cost — and specifies the port.

## 1. Object layout

**The rc word is the first member of every heap object.** The bit layout
ports scriptc's verbatim (`packages/runtime/src/scr_rc.h`):

```
bits  0-31   the reference count (PS_RC_COUNT)
bit  62      F: frozen  — unused in phase 1; reserved for frozen objects
bit  63      P: program-lifetime (immortal by construction)
bits 32-61   the layout id
```

The count never reaches 2^32. `PS_RC_IMMORTAL` (count all-ones) marks an
immortal object, and every count read goes through the masked count
accessor, never against the whole word — scriptc's exact discipline,
because an immortal object keeps its layout id.

**Layout id → Python type identity.** Where scriptc's layout id names a
class in the program's hierarchy, pyscriptc's names the Python type: the
runtime assigns each built-in type a fixed small id (`str` 1, `int` 2,
`float` 3, `list` 4, `dict` 5, `set` 6, `tuple` 7, `bytes` 8, `bool` 9 —
table in the runtime, stable across compilations) and the compiler assigns
user classes ids counting from the emitted-class base, per module. This is
what `type(obj)`, `isinstance` dispatch, the cycle collector's trace
descriptors, and eventually honest tracebacks key off — one numbering, no
parallel type tables. Bigint (parallel track A,
[#2332](https://github.com/sigilco/pyscriptc/issues/2332)) enters the same
table in the same layout pass: small ints stay i63-inline (tagged in the
low bit of the value word at the boundary where values become objects),
overflow escapes to a heap bigint object whose layout id shares the `int`
type identity — the divergence-1 retirement is a layout-pass customer, not
a bolt-on.

**Object shapes.** Today's shapes gain the word in front, nothing else
moves:

- `PsSeq` / `PsMap` (list, set, dict, tuple backing): rc word prepended;
  the membership/probe indices unchanged.
- `PsDyn` cells: rc word prepended; the arm payloads unchanged.
- `str`: stays a four-word value shell (len, data, count, flags) in
  registers and slots — the shell is not the object. The **backing bytes
  become the heap object**: allocation layout `[rc word][bytes]`, and the
  shell's data pointer addresses the bytes, so the rc word lives at
  `data - 8`. Concatenation, slicing and the str methods already allocate
  backing through runtime calls, so the insertion pass treats backing
  ownership as the object ownership; sharing of backing (a slice aliasing
  is not done today — every operation copies) means one backing one rc,
  which keeps the str-first insertion of stage 2 simple enough to prove
  the RSS plateau.
- Compile-time constants and interned strings are **immortal**: the
  emitter materializes them with `PS_RC_IMMORTAL` counts in the read-only
  image where possible (see below) or at module init. incref/decref on an
  immortal object is a no-op — one predictable branch, or none after
  elision proves the count statically.
- Module-scope objects and function frames are not special: frames stay
  stack-allocated non-objects (they never escape as values in the subset),
  module globals are slots whose *contents* are counted references like
  any other.

**Where immortal constants live.** Objects with immortal counts can sit in
the binary's read-only data only while nothing ever writes their rc word —
true by construction (the count never changes). Mutable-immediates
(containers built at module init) are allocated at runtime, immortalized
by the module-init path. The exact split is a stage-1 measurement, not a
design constraint.

## 2. The threading decision

The program's biggest single risk, priced before this doc finalized as the
issue required. Method: the spike's dense-copy shape verbatim
(`arcbench2.c`: 1000 long-lived objects, 20k iterations × 500 copy/store/
rebind/scope-exit rounds, nothing ever freed — the shape where rc traffic
is the whole cost), extended with the atomic variants
(`arcatomic.c`/`arcbiased.c`, artifacts in `/tmp/arcatomic/`). gcc -O2,
best of 5 reps, x86-64 Xeon:

| variant | time | overhead vs base | vs non-atomic |
| --- | --- | --- | --- |
| base (no rc traffic) | 0.007 s | — | — |
| non-atomic rc | 0.007 s | **0–4%** | 1x |
| atomic, seq_cst | 0.188–0.195 s | **2,656–2,890%** | **~28x** |
| atomic, ARC orderings (relaxed inc, release/acquire dec) | 0.185–0.197 s | 2,537–2,889% | ~28x |
| **biased** (owner-branch fast path, non-atomic owner updates) | 0.009 s | **16–27%** | **~1.1–1.3x** |

Two facts fall out:

1. **Atomic rc everywhere is not a viable baseline, even a temporary one.**
   On x86 every atomic RMW is lock-prefixed regardless of memory ordering,
   so seq_cst and the correct ARC orderings cost the same — and that cost
   is ~28x the rc traffic the spike bounded at 2.8%. Even discounting the
   pathological density of this shape by 10–30x for real programs, atomic-
   everywhere plausibly costs 30–100% on rc-dense real code where non-
   atomic costs 1–3%. Option (a) from the issue is measured dead, and the
   stage-2 RSS-plateau decision gate cannot tolerate it: a str-heavy
   program is exactly the dense-copy shape.
2. **Biased refcounting's fast path is nearly free** (~1.1–1.3x the
   non-atomic cost on the worst shape, dominated by one perfectly
   predicted branch) — cheap enough that there is no reason to ship
   anything worse even temporarily.

**Decision: biased refcounting, from the start — option (b), promoted
from measured optimization to the correctness baseline.** It is CPython
3.13+ free-threading's own production design, which is the strongest
possible reference implementation for a compiler whose brand is CPython
exactness:

- Each object carries the owner thread id beside its count. incref/decref
  compares the executing thread against the owner: match → plain
  non-atomic update of the local count (the fast path — CPython's own
  measurements put >99% of rc traffic on the owner thread in real
  programs, and pyscriptc's confined-by-default sharing shapes are more
  extreme still); mismatch → atomic update of a shared count.
- An object dies when both counts are zero. The final decref can happen
  on any thread; destruction runs there, exactly as in free-threaded
  CPython.
- Layout cost: the rc word's bits 0–31 hold the owner-local count; the
  shared count and owner tid live in a second header word on the small
  fraction of objects that ever get shared (allocated lazily on first
  non-owner incref — CPython's exact trick of zero-shared fast state),
  or unconditionally in a two-word header if stage-1 measurement says the
  lazy path's branch costs more than the memory. **This is the one open
  microdecision the doc leaves to stage 1, and it is a measurement, not a
  taste call.**

Option (c), scriptc's publish discipline (objects become immortal when
they cross threads), stays **rejected**: it diverges from CPython —
`sys.getrefcount` would lie, shared objects would never die (a leak in
exactly the long-running multi-threaded server shape this rearchitecture
exists to fix), and the Kotlin/Native autopsy stands.

One consequence must be documented honestly: today `memory-model.md`
promises "no use-after-free in compiled programs, ever" because nothing is
reclaimed. Once reclamation exists, cross-thread object sharing relies on
the biased counts being correct, and a data race on a container can now
corrupt counts as well as contents — still undefined behavior, same
contract, but the failure modes widen. The memory-model page gets its
reclamation paragraph rewritten in stage 3 (docs delta is merge criteria).

## 3. Allocator port

Port scriptc's small-object allocator (`scr_alloc.c`, 3,727 lines;
contract in `scr_rc.h`) as the substrate. The design in brief:

- **Size classes**: 40 classes — 8-byte steps up to 128 B, 16-byte steps
  to 512 B; larger blocks fall to the system allocator. The 49–56 B class
  widens to 64 B blocks rather than straddling cache lines.
- **The window**: one process-wide reservation handed out in 4 MiB chunks;
  a **chunk table** records each chunk's owner arena and class, so a free
  can tell in O(1) — one table lookup, no atomics — whether the block
  belongs to the freeing thread's arena (inline fast path) or not (slow
  path).
- **Per-thread arenas**: each thread carves its size classes from its own
  chunks; allocation and free of same-thread blocks are atomic-free. This
  composes exactly with biased refcounting: the common case (object
  allocated, used and freed on one thread) never touches an atomic
  anywhere in the system.
- **Free-list reuse with inline fast paths**: pop/push are a handful of
  instructions the backend inlines at allocation and release sites;
  slow paths (refill, cross-thread free, large blocks) are out-of-line
  runtime calls.
- Pages commit on first touch; huge pages only for classes already holding
  megabytes; `heap_trim` returns free-only pages after bulk death.

This is what makes ARC net-faster rather than merely correct — the spike's
shape-A inversion (65–78% faster than leaking) is entirely the free-list
reuse effect: freed memory is cache-hot, while the leaking heap pays cold
page faults forever. Without the allocator port, ARC's decref would call
the system free and the inversion dies. Hence the phase ordering: the
allocator lands first (stage 1) with everything still leaking — rc words
written, never decremented — so the RSS/wall-time baseline is measured
with the final allocator in place, and stage 2's gate measures ARC's delta
honestly.

Port shape: the C implementation ports as C into `ps_alloc.c` (the
pyscriptc runtime is C throughout), with the same ABI discipline — the
thread-hot state layout fixed so the LLVM backend can inline the fast
paths into emitted allocation/release sites, exactly as scriptc's
`llvm/alloc.ts` does. WASI gets the system-malloc fallback path (window
reservation needs `mmap` semantics; the chunk-table discipline still
applies, slow-path-only). The port is a port: same class table, same chunk
geometry, same ownership tagging — divergences only where pyscriptc's
object model forces them, each noted in the implementation PR.

## 4. Destructor semantics

CPython's contract, which refcounting makes reachable for the first time:

- `__del__` runs **at the moment the count reaches zero**, in the exact
  order CPython runs it — for reference-counted death that is
  deterministic: the final decref's thread, synchronously, before the
  decref returns. Container death cascades depth-first in CPython's
  order: the container's teardown decrefs its members in iteration order,
  and any member whose count hits zero finalizes before the teardown
  proceeds. Stage 3 adds destructor-ordering probes pinning this byte-
  exactly against the oracle, including the resurrection cases (a
  `__del__` that stores `self` somewhere re-increments the count and the
  object survives; CPython's semantics here are exact and we copy them —
  the object is never re-finalized).
- **PS4203 retires in stage 3.** Today `__del__` is refused at compile
  time because nothing could ever run it; with deterministic destruction
  the fence's stated reason stops existing. The retirement is a docs delta
  and a fence removal, gated on the ordering probes passing.
- `sys.getrefcount` becomes honest: it counts what CPython counts,
  including the temporary reference the call itself holds (CPython's
  famous off-by-one-surface: `getrefcount(x)` is one more than the number
  of bindings). Today there is no honest answer at all. The count a
  program observes includes implementation-visible references (container
  membership, active frames) exactly as CPython's does — the emitter must
  not elide refcount pairs in ways that change observable counts, which
  constrains elision to semantically invisible pairs (see section 5).
- Exceptions in `__del__`: CPython prints to stderr and continues
  (`Exception ignored in:`). Same bytes, same stream — a probe pins it.
- Weakrefs and `gc` interaction are stage-4 scope; the `gc` module surface
  stays as-is (a documented no-op layer) until then, per the program: no
  gc surface pretending to work.

## 5. Insertion-pass spec

The pass runs at the IR level after lowering, where ownership is explicit
and before backend emission — one pass, one place, no per-callsite
special cases. The emitter-rule tables below are the contract stage 2
implements str-first and stage 3 generalizes. "Owns" below: a counted
reference whose holder is responsible for exactly one decref.

### Acquisition and release rules

| event | rule |
| --- | --- |
| bind (name or slot first receives a reference) | the binding takes ownership of the evaluator's produced reference — no incref (the producer's reference transfers) |
| rebind | incref the new value first, then decref the old — never the reverse order (self-aliasing safety: `x = x` must not transiently hit zero) |
| scope exit | every owned binding still live decrefs exactly once, in reverse binding order |
| parameter passing | caller keeps ownership of its binding; the callee's parameter is a new owned reference — incref at the call boundary (or transfer, when elision proves the caller dead after the call) |
| container store | the container increfs what it stores; it owns one reference per stored member |
| container load | the load produces a new owned reference for the consumer — incref at load |
| container element death/removal | decref at removal, iteration order for wholesale teardown |
| return handoff | the returned value transfers the local's ownership to the caller — no incref+decref pair across the boundary |
| exception raise | the payload object is owned by the exception in flight; unwinding decrefs the abandoned frames' bindings exactly as scope exit does, in reverse order per frame, innermost frame first |
| exception catch | the caught binding owns one reference, decrefed at the handler's scope exit |
| immortal objects | incref/decref no-op — the count check is the first instruction of both helpers |

### Elision ladder — cheapest first, per the program

1. **Static single-ownership elimination**: a value provably bound once,
   consumed once, never aliased into a container or across a call it
   outlives — its count is statically 1, so both its incref and decref
   vanish. This is the common case for locals and it is where most of the
   cost disappears.
2. **Copy-out-then-drop pair elimination**: an incref immediately followed
   in the same ownership chain by a decref of the same object with no
   intervening escape — net zero, both vanish (Swift's release elision;
   the spike noted this removes most of even the residual dense-copy
   cost).
3. **Borrow inference**: a parameter or load whose consumer only reads
   and provably cannot outlive the borrow source — no count traffic at
   all, the reference is borrowed.
4. **FBIP reuse-at-count-1**: mutation in place when the count is
   provably 1 — **only where identity is unobservable** (the program
   cannot have captured `id()` or an `is` alias of the object). This is
   the Kawa/functional-but-in-place trick that makes immutable-update
   shapes fast; it is last because it is the only one that can change
   observable behavior when wrong, so it ships behind the identity-
   observability proof, never on speculation.

`sys.getrefcount` honesty constrains rungs 1–2: elision is legal only for
pairs no observer can see — pairs internal to one expression's evaluation.
References a program-visible binding holds must be counted, because
CPython counts them. In practice this costs nothing: the elidable pairs
are exactly the ones inside expression evaluation, which is where the
traffic is.

## Sequencing and decision gates

The stage map is the epic's; what this doc pins is what each gate measures:

- **Stage 1** (allocator + layout): everything still leaks — counts
  written, never decremented. Gate: RSS and wall-time vs master on the
  benchmark suite. The allocator should be neutral-to-faster on short
  shapes; the rc word costs one write per allocation.
- **Stage 2** (str-first ARC): gate is the **RSS plateau proof** —
  `leakproof.py` (887 MB/s today) plateaus — plus wall-time regression
  bounded per the spike's measurements. A regression beyond the bound is a
  stop, not a ledger entry.
- **Stage 3** (generalized ARC): destructor-ordering probes; PS4203
  retires; memory-model doc rewrite.
- **Stage 4** (cycles): Bacon–Rajan trial deletion ports from
  `scr_cycle.c` (2,714 lines, generational variant) with the trace/
  teardown descriptor pairs emitted per type. Interim documented behavior
  before stage 4: cycles leak — exactly `gc.disable()` semantics, a
  divergence-ledger entry with a retirement date, not silent.

Parallel tracks (bigint layout pass, traceback parity, extmod C ABI) consume
this doc's layout table and destructor ordering but do not gate the stages.
