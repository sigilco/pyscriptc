---
title: Memory model
description: The memory model of a compiled program: sequential consistency for data-race-free programs, the synchronization inventory, and the allocation facts that shape threaded code.
---

Compiled pyscriptc programs are native machine code on real operating system threads. There is no global interpreter lock: two threads execute Python-level code at the same time, on two cores. This page is the contract for what such a program may rely on. The surface itself (the `threading` module subset, patterns, and pitfalls) is in the [threads guide](/guide/threads/).

## The model: SC-DRF

The memory model is the one C11 and C++11 standardized, stated for Python programs:

- A program that is **data-race-free** observes **sequential consistency**: the execution is equivalent to some interleaving of the threads' operations in program order. Everything the synchronization primitives promise below holds exactly.
- A program with a **data race** has **undefined behavior**, and the undefinedness covers the whole program, not only the racy access. "It printed the right value in testing" is not evidence of correctness; a race that reads a stale counter today can read a half-written container header after the next compiler upgrade. The compiler and the hardware both reorder and cache aggressively, and nothing in the emitted code is obliged to read memory twice or to read it in the order the source suggests.

A data race is two accesses to the same memory from two threads, at least one of them a write, with no happens-before edge between them. Happens-before is built only from the synchronization inventory below; nothing else creates it. In particular, the following do **not** synchronize anything and do not make a race benign: reading a "small enough" value (a bool, an int), reading it "only once", aligning to a machine word, one thread being "almost done", or the value being written before the reader "probably started".

This is stricter than what CPython programmers rely on in practice. CPython's GIL makes many accidentally-racy programs work, because bytecode operations on one object rarely interleave at exactly the wrong moment. A compiled program has no such luck. Programs that were correct-by-accident under CPython must become correct-by-construction here, and the construction is always the same: every shared mutable state behind a lock, or handed over through one of the synchronizing channels below.

## The synchronization inventory

Happens-before edges come from these operations and nothing else:

| primitive | edge |
| --- | --- |
| `threading.Lock` / `RLock` | everything before `release()` on one thread is visible after `acquire()` succeeds on another |
| `threading.Event` | everything before `set()` is visible after `wait()` returns true |
| `threading.Condition` | as with a lock, plus everything before `notify`/`notify_all` is visible after `wait()` returns |
| `threading.Semaphore` | everything before a release is visible after an acquire that it unblocks |
| `threading.Thread.start()` | everything before the start call is visible inside the thread body |
| `threading.Thread.join()` | everything the thread did is visible after join returns |
| `queue.Queue` | everything before `put` is visible after the matching `get`; `task_done`/`join` synchronize the same way |
| `print` and stream writes | individual writes to a stream do not tear each other, but see the note below |

The standard patterns follow directly. A flag a worker sets and the main thread reads needs a lock or an event. A result handed back needs a queue or a join. A counter incremented from several threads needs a lock around read-modify-write. The test suite pins the canonical proof: eight threads at one million locked increments each land exactly on eight million, every time, under ThreadSanitizer.

`print` writes each piece with one locked stdio call, so no two writes ever interleave inside a single piece. A `print` of several pieces (`print(a, b)`) can interleave with another thread's output between the pieces. CPython makes the same non-guarantee; the discipline is the same too: if output order matters, format the whole line into one string first.

## Objects, containers, and sharing

Objects cross threads freely. Because nothing a program builds is ever reclaimed (see below), a reference one thread publishes can never dangle: there is no use-after-free in compiled programs, ever, and no reclamation race of any kind. This is a materially simpler situation than C++ or even CPython-with-free-threading, and it is deliberate.

What does not follow is container safety. `list`, `dict`, `set` and the other containers perform no internal locking. A concurrent mutation during a read or another mutation is a data race, and the outcome is undefined: the container's header and backing store are plain memory, so a reader can observe a half-updated pair. Treat every container as thread-confined unless every access is behind the same lock. The safe sharing shapes are:

- immutable snapshots: build the container, publish it through a synchronizing edge, mutate it never again,
- owned handoff: pass a container through `queue.Queue` or a join exactly once, after which only the receiver touches it,
- locked sharing: one lock guards every access, no exceptions.

`str`, `int`, `float`, `bool` and tuples of them are immutable, so sharing them needs no care beyond the publication edge itself.

Module-level globals are shared state like any other: visible to every thread, synchronized by nothing. The same rules apply.

## What the runtime synchronizes internally

A few runtime pieces carry their own locking so user code does not have to:

- the `random` module's generator state: `random.random()` and friends are safe to call from any thread, serializing internally the way CPython's module does,
- `queue.Queue` itself,
- the threading primitives,
- the memory allocator, by construction (see below),
- the embedded interpreter of the island: every entry into embedded CPython takes the interpreter's own GIL, so island calls from several threads are safe but mutually exclusive, and their relative order is unspecified.

Two pieces are deliberately not synchronized, and threaded programs must respect their confinement:

- the asyncio event loop and its poller are confined to the thread that runs the loop. The one sanctioned cross-thread interaction is the loop's own wakeup path, used by `asyncio.to_thread` internals,
- `logging` configuration (`logging.basicConfig` and the root level) should be set once from the main thread before workers start. The configuration state is currently unsynchronized; per-call logging after configuration is stable.

## Allocation and reclamation

The allocation facts shape what threaded programs cost:

- The runtime has no reference counts and no garbage collector, and the emitted code contains no free operation. Every object lives until the process exits.
- Allocation is a thread-local bump over 64KiB chunks: each thread advances its own cursor with no atomics and no locking except when a fresh chunk is chained, so allocation from many threads scales linearly.
- The consequence for long-running programs: memory grows monotonically. A threaded server that allocates per request never reclaims. Short-lived and bounded workloads are unaffected; genuinely long-running workloads should measure. This tradeoff is the standing memory-management direction, and it is independent of threading.

## Threads and process exit

A compiled process exits when the entry function returns, and exit terminates every thread immediately, including non-daemon threads still running. **This diverges from CPython**, which blocks interpreter shutdown until non-daemon threads finish. Measured on current master: a program whose main returns while a non-daemon thread sleeps 0.5s prints `main-exiting` and exits 0 without the thread's output; CPython prints the thread's output first. The gap is tracked as issue [#2061](https://github.com/sigilco/pyscriptc/issues/2061).

The discipline this imposes: a program must join the threads whose completion it relies on. If the work matters, `join()` it. Threads are otherwise anonymous background activity that the exit may cut off mid-statement, and since exit is immediate, there is no finalization window in which a dying thread can clean up. The `daemon` flag is accepted for source compatibility but currently has no observable effect, because both daemon and non-daemon threads die at the same point ([#2061](https://github.com/sigilco/pyscriptc/issues/2061)).

## Atomics and the absence of a relaxed tier

The subset has no atomic objects, no memory-ordering parameters, and no relaxed tier. There is no supported way to write correct lock-free code in user programs today. Every shared mutable state goes through the synchronization inventory above. If a profiler ever shows the locking itself as the bottleneck, the answer is restructuring (sharding the state, batching the handoff), not weaker synchronization.
