# Async concurrency spike: reverse bridge, ownership and WASM turns

Date: 2026-12-29. Status: spike for issue #2726, written after reading the current `ps_loop.c`, `ps_async.c`, coroutine lowering and memory-model contract. This is a design record, not a commitment to implement every stage in one PR. The deterministic-clock implementation lane is issue #2720. The exact thread-argument type hole found during the spike is issue #2725.

## Facts that constrain the design

- The event loop is an implicit singleton in `src/pyscriptc/runtime/ps_loop.c`: one ready queue, timer table, task table, fd table and current-task pointer. There is no user-visible loop object yet.
- Coroutines already compile as state frames. `create_task`, `gather`, `wait_for`, cancellation and TaskGroup delivery all build on those frames. This is the right Python-shaped unit of concurrency.
- The loop records are confined to the loop thread. `src/pyscriptc/runtime/ps_async.c` says so explicitly: the only concurrent writer today is `to_thread`, and that completion is guarded by its own mutex before the loop polls it.
- `ps_loop_wake_task` is not a public cross-thread bridge. It links a task directly into the loop's unsynchronized ready queue. Calling it from a worker would be a data race, not a feature.
- The reverse bridge is therefore not a matter of exporting one existing function. It needs a synchronized handoff queue, a loop-thread drain and a wakeup policy.
- The closure machinery already proves that callables plus bound arguments can cross into a worker for `threading.Thread` and `asyncio.to_thread`. The same representation is the natural input for callbacks going back to the loop.
- The memory model is SC-DRF. Containers perform no internal locking. The safe shapes are immutable snapshots, owned handoff and locked sharing. There is no relaxed user-facing atomic tier, and this spike does not propose one.
- WASM preview1 in the current lane has no sockets, user threads, dynamic loading or subprocesses. The fd poller is a stub. Timer-only and internal cooperative asyncio shapes still run inside the module's own scheduler; a queue handoff between two internal tasks was verified in a `wasm32-wasi-musl` command module during the spike.
- The run boundary itself is not yet strong enough for a reverse bridge. `ps_loop_drive` returns when no timer, fd, thread or subprocess row remains, even if the root task is still parked on an internal primitive. It also lacks the shutdown pass that cancels outstanding tasks after the root completes. The spike reproduced the first shape with an `asyncio.Event` wait returning success from `asyncio.run`; issue #2728 tracks the run-boundary fix.

## Decision: no goroutines

Do not copy goroutines or add preemptive green threads.

Python semantics already have explicit suspension points, cancellation delivery, exception propagation and task ownership. Preemptive green threads would introduce a second concurrency model whose interruption points do not match `await`, whose cancellation would not be Python cancellation, and whose shared-memory behavior would conflict with SC-DRF. The existing coroutine state frames are the correct compile-time representation: they make suspension explicit, portable across native and WASM targets, and compatible with deterministic scheduling.

The useful lesson from goroutine runtimes is narrower: structured admission of work, deterministic test scheduling and explicit handoff ownership. Those can be added without changing Python's concurrency semantics.

## Reverse bridge design

The user-facing goal is the CPython pair:

- `loop.call_soon_threadsafe(callback, *args)` for fire-and-forget callbacks,
- `asyncio.run_coroutine_threadsafe(coro, loop)` for coroutines with a thread-safe future result.

The implementation should be staged. Skipping the early stages would hide the hard parts in the largest stage. Issue #2728 is a prerequisite rather than a polish item: an external thread can only wake a loop whose lifetime is still defined, and a loop that can return while the root task is parked cannot honor the bridge contract.

### Stage R1: loop identity

Add an opaque `AsyncEventLoop` class type and lower `asyncio.get_running_loop()` inside a coroutine. The runtime value can initially be a sentinel handle for the one running loop, because the compiled runtime has one implicit loop. The handle is not a promise that multiple independent loops exist.

The call must fail outside a running loop. The annotation surface should accept `asyncio.AbstractEventLoop` as the spelling users write, while internally mapping it to the opaque runtime class.

This stage is small but necessary: both reverse-bridge APIs need a loop value, and making the sentinel explicit avoids passing raw task pointers or relying on ambient global state in user code.

### Stage R2: `call_soon_threadsafe`

The compiler side can reuse the closure binding shape used by `threading.Thread` and `asyncio.to_thread`: type-check the callable and arguments, bind the arguments into the closure environment, and pass one env-first callable pair to the runtime.

The runtime side needs a thread-safe FIFO queue owned by the loop:

1. The worker allocates a handoff row and pushes it under a mutex or an equivalent atomic protocol.
2. The push is the synchronizing edge. Everything the worker did before the push is visible to the loop after the loop-thread pop.
3. The loop drains detached rows on the loop thread before the next ready-queue drain.
4. A closed or not-running loop rejects the push instead of queuing memory nobody will drain.
5. The wakeup must be explicit. Writing the poller self-pipe is enough when the loop is parked in the poller, but timer-only loops currently sleep outside the poller. Either the loop must always park on the self-pipe once the bridge is in use, or bridge-enabled waits must use a bounded wake cadence. The former is the right design; the latter is only a migration shim.

Callback exception semantics need a decision before implementation. CPython does not let an exception in a `call_soon` callback kill the loop; it reports through the loop exception handler and continues. pyscriptc has no loop exception-handler surface today. Silently killing the process would be a divergence worth recording, but it should be a conscious boundary in the first implementation rather than an accident.

### Stage R3: `run_coroutine_threadsafe`

This is larger than R2 because completion has to cross back to the worker.

The safe shape is:

1. The worker enqueues the coroutine frame through the same synchronized handoff queue.
2. Only the loop thread calls `ps_task_new` and links the task to a future record. Worker threads never mutate the task table directly.
3. The future record owns a mutex and condition variable, plus done, result, exception and cancellation state.
4. Task completion notifies the future on the loop thread through an explicit completion hook. The worker side must not poll task fields directly; those fields are loop-thread state.
5. `future.result(timeout)` blocks on the condition variable and copies the statically sized result out under the future lock.
6. Cancellation needs a real protocol. Setting a flag in the future is not enough, because only the loop thread may cancel the task safely.

The first implementation should narrow the result surface rather than pretending arbitrary Python objects are safe. Scalars are simple. `str` and `bytes` need retained ownership across the handoff. Containers and class instances should wait for the ownership proof work below. `concurrent.futures.Future` also needs its own small typed surface (`done`, `result`, `exception`, `cancel` at minimum), distinct from `asyncio.Task`.

### Stage R4: deterministic bridge tests

Issue #2720 introduces the deterministic virtual-clock direction separately. The initial clock refuses `to_thread`, subprocesses and fd waits because their completion is external. The reverse bridge needs an explicit deterministic model before those tests can combine:

- injected callbacks should be observable as queued events in test order,
- virtual time should advance only after the ready queue and injected queue are both empty,
- scripted test inputs should control when a worker completion becomes visible.

Without that layer, bridge tests will either be slow real-time races or will test only one lucky interleaving.

## Ownership around CPU parallelism

The memory-model page already names the correct user shapes: immutable snapshots, owned handoff and locked sharing. The implementation gap is that these are disciplines, not proof types.

The first prerequisite is representation correctness at the boundary. The spike found that `threading.Thread` and `threading.Timer` checked only the outer type kind, so a `list[str]` could be bound for a target taking `list[int]`. That is fixed as issue #2725 in the accompanying PR. It does not solve ownership, but type erasure at the boundary would make every later proof meaningless.

The ownership ladder should stay conservative:

1. Exact static types at every thread and reverse-bridge boundary.
2. Structured worker pools over `queue.Queue` plus `join`, so the common CPU fan-out shape has one audited implementation rather than ad hoc thread graphs.
3. Immutable snapshots. Deep-frozen containers or immutable byte/string payloads can be shared after publication. The ARC frozen bit is a natural implementation hook, but mutating methods need to respect it before it is a proof.
4. Owned handoff. A future `Portable[T]` proof should mean the sender gives up every usable reference at the handoff. This needs escape and provenance analysis, not only a runtime flag.
5. Shareable proof types. A future `Shareable[T]` should mean deeply immutable or externally synchronized. User-facing relaxed atomics stay out either way.

The important boundary is that ARC atomicity is not ownership proof. Atomic refcounts can keep memory alive across threads, but they do not prove a container is immutable, uniquely owned or safe to mutate. Treating them as equivalent would recreate data races safely enough to corrupt memory later rather than immediately.

Implementation addendum, issue #2751: `pyscriptc.pool_map` is the first structured worker-pool surface. The generated implementation copies the input list before workers start, preallocates one output list and one error list per worker before any thread starts, and passes each worker an immutable integer work packet. Workers index those preallocated slots rather than receiving generic output lists as thread parameters; that keeps the thread-target boundary concrete while the generic helper still specializes per input/output type. The slots are written only by their owning worker and read by the caller only after join. The snapshot remains shallow, mutable element objects are outside the proof, and `Portable`/`Shareable` remain unimplemented future proof types rather than documentation claims.

## WASM turn-taking boundary

There are two different statements that must not be conflated.

Internal asyncio tasks in a `wasm32-wasi-musl` command module are not host-turn-taking. The scheduler is inside the module. Once `_start` is running, a task waiting for a later internal task can complete because the loop itself runs the later task. The spike verified this with an `asyncio.Queue` producer and consumer under wasmtime.

Host progress is turn-taking. While `_start` or a reactor export is active, the host cannot process another callback that the module might be waiting for. If a module waits for an event that can only be delivered after control returns to the host, the program deadlocks by construction. This is not a scheduler bug and not something a queue implementation can fix.

The current WASM lane mostly avoids that trap by omission: sockets, subprocesses, user threads and dynamic loading are absent, and the fd poller is a stub. That is an honest but narrow boundary. Any future host-event import, browser callback or reactor continuation must either implement an explicit continuation/turn protocol or refuse the suspension at compile time. Pretending the host callback is ordinary asyncio IO would create the exact deadlock shape above.

For the reactor library lane, the export ABI is synchronous today: initialize, then call typed exports. There is no user-facing continuation ABI for an export to suspend and resume across host turns. Async embeddings therefore remain outside the supported reactor surface until that protocol exists.

## Recommended implementation order

1. Land deterministic timer-only testing independently (issue #2720).
2. Land exact boundary typing everywhere a callable crosses threads (issue #2725 is the first hole found).
3. Fix the `asyncio.run` lifetime boundary (issue #2728): cancel outstanding tasks at root completion and keep an unfinished root alive.
4. Add loop identity and `call_soon_threadsafe` for `None`-returning callables, with callback exception semantics explicitly decided.
5. Add structured worker-pool helpers only if they reduce duplicated user thread graphs; do not let them become a second concurrency model.
6. Add `run_coroutine_threadsafe` with the future protocol narrowed to ownership-safe result types.
7. Extend deterministic testing to scripted bridge events.
8. Design proof types only after the handoff paths are stable.

This order keeps the reverse bridge small, keeps green threads out, and avoids promising ownership properties the compiler cannot yet prove.
