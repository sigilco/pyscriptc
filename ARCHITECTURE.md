# pyscriptc architecture — the 0.13.0 rearchitecture in diagrams

This document carries the memory-management rearchitecture ([#2337](https://github.com/sigilco/pyscriptc/issues/2337)) in pictures, written so a newcomer can reconstruct the design without reading the emitter. It grows per stage — each stage's merge criteria include its section here. The design itself is specified in `docs/superpowers/plans/arc-port-design.md`; this file is the orientation map, not the spec.

## The stage ladder

```
  stage 1            stage 2           stage 3              stage 4
  object layout  →   str-first ARC  →  generalized ARC   →  cycle collection
  + allocator        insertion        + deterministic       (Bacon–Rajan
                                         destruction         trial deletion)

  counts written,   counts move on    every heap object     cycles reclaimed;
  never read        str backing       counted; PS4203       the leak is
  (everything       (RSS plateaus)    retires               closed fully
  still leaks)
```

Each stage lands shippable on master: no integration branch, every probe byte-identical or a reviewed divergence-ledger entry.

## Stage 1: the object layout

Every heap object carries one 8-byte refcount word directly in front of its data. A pointer to object memory always means *the data*; the word lives at `data - 8`.

```
            data - 8                    data
              ↓                          ↓
              ┌──────────────────────────┬─────────────···──┬────┐
              │      refcount word       │   object bytes   │ \0 │
              └──────────────────────────┴─────────────···──┴────┘
               8 bytes                    n bytes            1 byte
               (strings are zero-terminated; the terminator is part of
                the allocation but not the length)
```

The word's bitfield:

```
  bit  63            62          61 ···· 32                        31 ···· 0
  ┌──────────────┬──────────────┬────────────────┬──────────────────────────┐
  │  PROGRAM     │   FROZEN     │   layout id    │       refcount           │
  │  LIFETIME    │              │   (30 bits)    │       (32 bits)          │
  └──────────────┴──────────────┴────────────────┴──────────────────────────┘
```

- **refcount** — how many owners the object has. All-ones (`0xFFFFFFFF`) means *immortal*: the count never moves, so incref/decref on an immortal object are no-ops and cost almost nothing.
- **layout id** — what kind of object this is: str 1, int 2, float 3, list 4, dict 5, set 6, tuple 7, bytes 8, bool 9. Stage 2's ARC insertion is str-first — only layout 1 participates at first.
- **FROZEN** — set when an object becomes deeply immutable (shared across threads without synchronization).
- **PROGRAM LIFETIME** — the object lives as long as the program; never freed. Compile-time constants are born this way.

### Immortal constants

Every compile-time string constant is emitted as an immortal heap object inside the binary itself:

```
  @ps.str.3 = constant [14 x i8] "\FF\FF\FF\FF\01\00\00\80hello\00", align 8
                                 └──────┬──────┘└┬┘└──┬──┘
                                  refcount    layout  "hello"
                                  all-ones    id = 1     +
                                  + PROGRAM   (str)   terminator
                                  LIFETIME
```

The value the program passes around points at `hello` — 8 bytes into the array — so `data - 8` is the rc word exactly like runtime-produced backing. When ARC emits a retain/release pair on a constant, the operation reads the immortal count and does nothing. That is what makes constants free to share: they never copy, never count, never die.

### Where string memory comes from

Runtime string memory is born through exactly one primitive — `ps_str_backing(n)` — which allocates `8 + n + 1` bytes, writes the rc word, zero-terminates, and answers the data pointer. Every release routes through exactly one function — `ps_str_release` — so stage 2's change from "free unconditionally" to "decrement and maybe free" is a one-function change.

The pairing invariant, machine-checked by the crashes it prevents:

```
  backing-shaped memory  →  released only through ps_str_release
  plain memory           →  freed only through the system free
```

Modules keep one of two economies, written down as data in `src/pyscriptc/runtime/runtime-abi.json`:

```
  backing economy (ps_rt, ps_io, ps_codec, …)          plain economy (ps_email, ps_argparse, …)
  ────────────────────────────────                     ─────────────────────────────────
  string memory is backing-shaped throughout           internal memory is plain malloc/free
  every release is ps_str_release                      escaping values copy through ps_buf_copy
                                                       at the boundary
```

## Stage 1: the allocator

`ps_alloc` carves memory out of a fixed low-address window reserved at startup, organized so the common case never touches the system allocator:

```
  the window (fixed low address — inside ThreadSanitizer's shadow range)
  ┌────────────────────────────────────────────────────────────────┐
  │ chunk table │  arena 0  │  arena 1  │  arena 2  │  …           │
  └────────────────────────────────────────────────────────────────┘
                 per-thread   size-classed free lists inside each arena:
                 no locking
                 on the hot        ┌─ 16B ─┬─ 32B ─┬─ 48B ─┬─···─┐
                 path              │ free →│ free →│ free →│     │
                                   └───────┴───────┴───────┴─────┘
```

- **size classes** — small allocations round to a class; freeing pushes onto the class's free list; allocating pops. Same-thread reuse is a pointer chase.
- **per-thread arenas** — each thread allocates from its own arena, so the hot path takes no lock.
- **cross-thread frees** — memory freed on a thread other than its owner goes to the owning arena's remote-free list; the owner reclaims it on its next allocation pass.
- **the chunk table** — answers "which arena owns this pointer" in O(1), which is what makes remote frees routable.
- **foreign memory** — `ps_free` of memory outside the window forwards to the system free (`ps_sa_free_foreign`). This is the tripwire that caught the pairing violations of the step-3 conversion: any backing/plain mismatch crashes loudly instead of corrupting silently.

Platforms without the fixed-window mmap semantics (Windows, WASI) take the design's system-malloc fallback in v1; the rc-word layout is identical either way.

## Later stages (sections land with the stages)

- **The ARC insertion flow** — where retain/release emission happens in lowering (stage 2/3).
- **Cycle collection** — the Bacon–Rajan trial-deletion shape (stage 4).
- **The dev/release backend tier** — the cranelift lane's place in the pipeline.
