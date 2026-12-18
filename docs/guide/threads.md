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

`asyncio.to_thread` is also lowered, with its own receipt probes, so CPU-bound work can leave the event loop thread in async programs.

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

## Pitfalls the GIL never taught you

**"It worked under CPython" is not evidence.** The GIL serialized your accidental races at bytecode granularity. Native execution interleaves at machine-instruction granularity on two cores. Anything shared without synchronization is a bug even when it prints the right answer.

**A race is not a wrong answer, it is no answer.** The temptation is to test whether the racy version "still works". Under the memory model a racy program has undefined behavior, full stop: the correct-looking output today is timing luck, and the failure mode after a compiler upgrade can be arbitrary. Fix the race, do not measure it.

**print is not a logging facility.** Writes of one piece do not tear, but `print(a, b)` can interleave with another thread between the pieces, and interleaved output misleads debugging more than it helps. Format into one string first, or route worker output through a queue to one printing thread.

**Exceptions in threads do not kill the process.** Like CPython's `threading.excepthook`, an exception escaping a thread body prints `Exception in thread <name>:` and the process keeps running with its own exit code. A thread whose result matters should capture its own errors and publish them through the result channel, or failures become silent absence.

**Do not share containers, share ownership.** The comfortable CPython shortcut of several threads reading a dict "because nobody writes it" is fine only if it is truly never written after publication, and publication has to go through a synchronizing edge (start, join, put, a lock). The same dict mutated by anyone anywhere needs the lock everywhere.

## What threaded programs cost

Allocation never reclaims, so memory grows monotonically with total work performed, on every thread. For bounded work (a parallel build step, a fan-out computation) this is irrelevant. For a threaded server processing unbounded requests it is the central capacity fact: measure before committing, and prefer process-level restartability or the async lane for genuinely long-running services. The reasoning behind this tradeoff is in the memory model page's allocation section.

## Relationship to the asyncio lane

Threads and asyncio solve different problems in compiled programs. asyncio (single-threaded, one loop) is the right lane for IO-concurrent work: many sockets, many timers, one thread, no synchronization questions at all. Threads are the lane for CPU-parallel work and for calling blocking libraries. The two compose through `asyncio.to_thread`, which is the sanctioned way to push blocking work off the loop thread; the reverse direction, talking to the loop from a worker thread, is confined to the runtime's own wakeup path and is not user surface today.
