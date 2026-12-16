# futures: the concurrent.futures lane verdict

Issue #173's spike finding confirmed and shipped: **ThreadPoolExecutor,
Future and wait need zero compiler work** - threading phases 1+2 (Lock,
Event, Condition, Semaphore, Thread) and queue.Queue already lower, so
the executor is a pure-Python package in the compilable subset, running
under plain CPython for debugging and lowering under pyscriptc. The
two-worlds receipt is byte-identical across submission, object-erased
results, exception capture, queued cancellation and the wait barrier.

## The shapes the subset forces

Each difference from the stdlib surface is a type-system fact, not a
choice:

- `submit` takes a zero-argument callable; the heterogenous `*args`
  tuple of the stdlib spelling is not representable in a monomorphic
  type system. The caller spells the closure: `pool.submit(lambda:
  add(2, 3))`.
- The future's result is object-erased and narrows with isinstance -
  the pool cannot know what a caller's closure returns.
- A bounded wait is `result_in(seconds)`/`exception_in(seconds)`; the
  stdlib's optional-timeout parameter would need a `float | None` union.
- Workers are daemon threads and shutdown is explicit: a native binary
  has no interpreter finalization to join stragglers.
- `cancel` covers not-yet-started work only, exactly as CPython.
- No ProcessPoolExecutor; `as_completed` is not in this version (its
  faithful completion ordering needs per-watcher finish state).

## Substrate gaps found and worked around

Two compiler facts the package shapes around, each a candidate for a
compiler ticket if the ergonomics matter:

- A `threading.Thread` target must be a plain module-level def: the
  lowering reads the target's arity from the def, and a bound method's
  hidden self parameter confuses the count (PS2003).
- Calling a function-valued field directly fences (PS2001); copying the
  field to a local first lowers fine.
- The native queue has no slot for a function value, so work items live
  in the pool's locked table and the queue carries int tokens - the
  indexed-shape pattern of the subset.
- Covariance of a lambda into `Callable[[], object]` works inline; a
  named def types exactly, so workers annotate `-> object`.
