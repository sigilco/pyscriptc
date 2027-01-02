---
title: Threads guide
description: Writing threaded programs in compiled Python: the threading subset, the patterns that work, and the pitfalls the GIL never taught you.
---

Compiled pyscriptc programs run threads as real operating system threads, in parallel, with no global interpreter lock. This is a genuine difference from CPython programming: parallelism is real, and so are data races. This guide is the practical half; the contract everything rests on is the [memory model](/reference/memory-model/).

## The threading subset

The lowered surface of the `threading` module:

| construct | notes |
| --- | --- |
| `threading.Thread(target=f, args=(...), name=..., daemon=...)` | `args` must be a tuple, even empty; `name` a constant str, `daemon` a constant bool |
| `t.start()`, `t.join()`, `t.is_alive()`, `t.name`, `t.daemon` | join synchronizes: everything the thread did is visible after it |
| `threading.Lock()`, `threading.RLock()` | real pthread mutexes; `with lock:` works |
| `lock.acquire()`, `lock.release()`, `lock.locked()` | `acquire` takes constant `blocking`/`timeout`; the timeout is in seconds |
| `threading.Event()` | `set`, `clear`, `is_set`, `wait` |
| `threading.Condition()` | the wait/notify primitives on an internal lock |
| `threading.Semaphore(value)` | counting semaphore |
| `threading.get_ident()`, `threading.active_count()` | |

`queue.Queue`, `LifoQueue` and `SimpleQueue` lower with `put`/`get`/`task_done`/`join`/`empty`/`full`/`qsize` and are the preferred handoff mechanism. `threading.local`, `threading.Timer`, `threading.current_thread` and `main_thread` are not in the subset.

`asyncio.to_thread` is also lowered, with its own receipt probes, so CPU-bound work can leave the event loop thread in async programs. The reverse direction is lowered too: a worker can call back into the loop through the reverse bridge below.

## The five patterns that cover almost everything

**1. Worker pool with a queue.** The workhorse shape: workers block on `queue.get`, the producer puts, `None` or a sentinel ends the day. Everything is synchronized by the queue itself; no additional locking is needed for the handoff.

```python
import queue
import threading


def worker(q: queue.Queue, out: queue.Queue) -> None:
    while True:
        item = q.get()
        if item is None:
            q.task_done()
            return
        out.put(item * 2)
        q.task_done()
```

**2. Bounded parallel map.** Fan out N threads over pre-sliced input, join all of them, concatenate. No shared mutable state at all: each thread writes only its own output list, and `join` publishes it. This is the fastest correct shape because it never contends.

**3. Locked shared counter/table.** When state really is shared, exactly one lock guards every access, including the reads. The increment has to be inside the lock: read-modify-write is three operations, and the race window is between them.

**4. Event for one-shot signals.** Cancellation or shutdown requests: an `Event` the workers poll inside their loop. Do not use a plain bool global for this; under the memory model a plain bool read can be cached forever, so the worker may literally never observe the write.

**5. Daemon for background work you do not join.** Process exit joins every alive non-daemon thread first, like CPython: a worker you never join still finishes its current work before the process exits, and one that never finishes blocks exit forever. Threads doing truly unbounded background work should be `daemon=True` so exit does not wait on them.

## Structured worker pools: `pyscriptc.pool_map`

`from pyscriptc import pool_map` is the one spelling in both worlds: under CPython it is ordinary Python in the package, and under pyscriptc the compiler desugars it to the same chunked-worker composition over `threading.Thread`. `pool_map(fn, xs, workers)` applies `fn` to every element of `xs` across `workers` threads and answers the results concatenated in input order.

The ownership boundary is structural, not voluntary. The input list is copied before the workers start, so later caller mutation cannot retroactively change the scheduled work; the snapshot is shallow, so scalar immutable values are the supported safe case and callers must not mutate element objects concurrently. Each worker receives a fresh output slice and error slot; only the worker writes them, and the caller reads them only after `join()`. A worker exception is captured, all workers are joined, and the earliest input-order exception is re-raised by the caller as a `ValueError` carrying the original message: the exception object itself cannot cross the thread boundary in the subset, so its type narrows where CPython re-raises the original object. `workers < 1` raises `ValueError`, and an empty input answers `[]`.

The v1 surface is intentionally scoped to plain function values and list inputs. Mutable shared output collection, worker pools as long-lived objects, and proof-typed sharing remain out of scope.

## Pitfalls the GIL never taught you

**"It worked under CPython" is not evidence.** The GIL serialized your accidental races at bytecode granularity. Native execution interleaves at machine-instruction granularity on two cores. Anything shared without synchronization is a bug even when it prints the right answer.

**A race is not a wrong answer, it is no answer.** The temptation is to test whether the racy version "still works". Under the memory model a racy program has undefined behavior, full stop: the correct-looking output today is timing luck, and the failure mode after a compiler upgrade can be arbitrary. Fix the race, do not measure it.

**print is not a logging facility.** Writes of one piece do not tear, but `print(a, b)` can interleave with another thread between the pieces, and interleaved output misleads debugging more than it helps. Format into one string first, or route worker output through a queue to one printing thread.

**Exceptions in threads do not kill the process.** Like CPython's `threading.excepthook`, an exception escaping a thread body prints `Exception in thread <name>:` and the process keeps running with its own exit code. A thread whose result matters should capture its own errors and publish them through the result channel, or failures become silent absence.

**Do not share containers, share ownership.** The comfortable CPython shortcut of several threads reading a dict "because nobody writes it" is fine only if it is truly never written after publication, and publication has to go through a synchronizing edge (start, join, put, a lock). The same dict mutated by anyone anywhere needs the lock everywhere.

## What threaded programs cost

Allocation never reclaims, so memory grows monotonically with total work performed, on every thread. For bounded work (a parallel build step, a fan-out computation) this is irrelevant. For a threaded server processing unbounded requests it is the central capacity fact: measure before committing, and prefer process-level restartability or the async lane for genuinely long-running services. The reasoning behind this tradeoff is in the memory model page's allocation section.

## The reverse asyncio bridge

Inside a running coroutine, `asyncio.get_running_loop()` answers the opaque loop handle. Pass that handle to a worker as a `threading.Thread` argument; the worker can then use the two cross-thread entry points:

| construct | notes |
| --- | --- |
| `loop.call_soon_threadsafe(callback, *args)` | `callback` must return `None` and every parameter must be bound by positional `args`; arguments narrow to scalar, `str` and `bytes` values; the callback runs on the loop thread; the handle object CPython returns is not represented, so the call evaluates as a statement |
| `asyncio.run_coroutine_threadsafe(coro, loop)` | only the loop thread creates and drives the task; the worker receives a `concurrent.futures.Future[T]` |
| `loop.is_closed()` | safe to call while holding a stale handle; a handle never becomes valid again after its run ends |

The future surface is `done()`, `result(timeout=None)`, `exception(timeout=None)`, `cancel()` and `cancelled()`. A coroutine result crossing the bridge is narrowed to `None`, `int`, `float`, `bool`, `str` and `bytes`; container and class-instance results fence at compile time until the ownership proof types land. `result()` re-raises the coroutine's exception in the waiting worker, timeout uses `concurrent.futures.TimeoutError`, and cancellation uses the distinct `concurrent.futures.CancelledError` class. An exception raised inside a reverse callback is reported as an event-loop callback exception and the loop keeps running; pyscriptc does not yet format CPython's full callback traceback or expose `loop.call_exception_handler`.

The loop still has to be running when the worker submits. Like CPython, a submission after the run closes raises `RuntimeError`, so a program that starts a worker immediately before its root task returns needs another synchronization point that keeps the run alive until the worker has handed work back.

The bridge is a synchronizing handoff, not a license to share mutable objects. Scalar callback arguments are copied into the bound closure; `str` and `bytes` are immutable values the runtime retains across the handoff. Mutable containers and class instances fence at compile time as explicit callback arguments. Captured state inside a callable or coroutine still follows the memory-model publication rules. Coroutine objects cross by ownership handoff: the worker creates the object, the loop thread becomes the only thread that drives it.

On the WASI targets the reverse bridge is native-only, like extra threads generally: a compile that reaches it is refused before linking. This is also the explicit turn-taking boundary for browser-style wasm hosts. An internal pyscriptc task is scheduler-local; if it waits for progress that requires the host to run another task or re-enter the module, a synchronous WASI command cannot make that progress. Host-mediated wasm concurrency needs a host yield/bridge design rather than this pthread-backed surface.

## Relationship to the asyncio lane

Threads and asyncio solve different problems in compiled programs. asyncio (single-threaded, one loop) is the right lane for IO-concurrent work: many sockets, many timers, one thread, no synchronization questions at all. Threads are the lane for CPU-parallel work and for calling blocking libraries. The two compose in both directions: `asyncio.to_thread` pushes blocking work off the loop thread, and the reverse bridge injects loop callbacks or coroutines back from a worker.
