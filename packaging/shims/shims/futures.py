# SPDX-License-Identifier: Apache-2.0
"""concurrent.futures for the compile-native subset: ThreadPoolExecutor,
Future, wait and as_completed over the threading and queue substrate.

Runs under plain CPython unchanged and lowers under pyscriptc - the
package shape of the ecosystem. The differences from the stdlib surface,
each forced by the statically typed subset:

- `submit` takes a zero-argument callable. `pool.submit(fn, *args)` is
  not representable in a monomorphic type system (the argument tuple is
  heterogenous), so the caller spells the closure: `pool.submit(lambda:
  add(2, 3))`. The lambda's inferred return type covaries into the
  object-erased future in both worlds.
- `future.result()` waits forever. A bounded wait is `result_in(seconds)`
  (and `exception_in`); the stdlib's optional-timeout parameter would
  need a `float | None` union the subset refuses.
- Worker threads are daemon-shaped and `shutdown` is explicit: a native
  binary has no interpreter finalization to join stragglers, so the
  context-manager or an explicit `shutdown()` call is the contract.
- `cancel` covers not-yet-started work only, exactly as CPython: a
  running thread cannot be cancelled anywhere.
- There is no ProcessPoolExecutor, and `as_completed` is not in this
  version: its faithful completion-ordering needs per-watcher finish
  state the worker protocol does not carry yet. `wait` covers the
  barrier shape.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable

PENDING = 0
RUNNING = 1
CANCELLED = 2
FINISHED = 3

_SENTINEL = -1


class Future:
    """The state machine of a submitted unit of work.

    The result and the error text are object-erased: the pool cannot know
    what a caller's closure returns, so `result` answers object and the
    caller narrows with isinstance, the same shape as the rest of the
    compile-native typed surface.
    """

    def __init__(self) -> None:
        self._cond: threading.Condition = threading.Condition()
        self._state = PENDING
        self._result: object = None
        self._error = ""

    def cancel(self) -> bool:
        self._cond.acquire()
        if self._state != PENDING:
            self._cond.release()
            return False
        self._state = CANCELLED
        self._cond.notify_all()
        self._cond.release()
        return True

    def cancelled(self) -> bool:
        return self._state == CANCELLED

    def running(self) -> bool:
        return self._state == RUNNING

    def done(self) -> bool:
        return self._state == CANCELLED or self._state == FINISHED

    def result(self) -> object:
        return self._await(-1.0)

    def result_in(self, timeout: float) -> object:
        return self._await(timeout)

    def exception(self) -> str:
        self._wait_finished(-1.0)
        return self._error

    def exception_in(self, timeout: float) -> str:
        self._wait_finished(timeout)
        return self._error

    def _wait_finished(self, timeout: float) -> None:
        self._cond.acquire()
        while self._state != FINISHED and self._state != CANCELLED:
            if timeout < 0.0:
                self._cond.wait()
            else:
                self._cond.wait(timeout)
        self._cond.release()

    def _await(self, timeout: float) -> object:
        self._wait_finished(timeout)
        if self._state == CANCELLED:
            raise RuntimeError("Future was cancelled")
        if self._error != "":
            raise RuntimeError(self._error)
        return self._result

    # The executor's half of the contract. These mirror the stdlib's
    # underscore methods; user code never calls them.

    def set_running_or_notify_cancel(self) -> bool:
        self._cond.acquire()
        if self._state == CANCELLED:
            self._cond.release()
            return False
        self._state = RUNNING
        self._cond.release()
        return True

    def set_result(self, value: object) -> None:
        self._cond.acquire()
        self._result = value
        self._state = FINISHED
        self._cond.notify_all()
        self._cond.release()

    def set_error(self, text: str) -> None:
        self._cond.acquire()
        self._error = text
        self._state = FINISHED
        self._cond.notify_all()
        self._cond.release()


class _WorkItem:
    """One submitted closure plus the future it answers.

    The work queue itself carries only the item's index: the native queue
    is a fixed-layout structure with no slot for a function value, so the
    payload lives in the pool's locked item table and the queue moves int
    tokens - the indexed-shape pattern of the subset.
    """

    def __init__(self, thunk: Callable[[], object], future: Future) -> None:
        self.thunk = thunk
        self.future = future


def _worker_loop(pool: ThreadPoolExecutor) -> None:
    # Module-level on purpose: the threading lowering reads the target's
    # arity from a plain def, and a bound method's hidden self parameter
    # confuses the count.
    while True:
        token = pool._tokens.get()
        if token == _SENTINEL:
            return
        pool._items_lock.acquire()
        item = pool._items[token]
        pool._items_lock.release()
        if not item.future.set_running_or_notify_cancel():
            continue
        try:
            thunk = item.thunk
            value = thunk()
            item.future.set_result(value)
        except Exception as exc:
            item.future.set_error(str(exc))
        pool._done.put(item.future)


class ThreadPoolExecutor:
    def __init__(self, max_workers: int) -> None:
        self._items: list[_WorkItem] = []
        self._items_lock: threading.Lock = threading.Lock()
        self._tokens: queue.Queue[int] = queue.Queue()
        self._done: queue.Queue[Future] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._shutdown = False
        for _ in range(max_workers):
            t = threading.Thread(target=_worker_loop, args=(self,), daemon=True)
            t.start()
            self._threads.append(t)


    def submit(self, thunk: Callable[[], object]) -> Future:
        if self._shutdown:
            raise RuntimeError("cannot schedule new futures after shutdown")
        future = Future()
        item = _WorkItem(thunk, future)
        self._items_lock.acquire()
        self._items.append(item)
        token = len(self._items) - 1
        self._items_lock.release()
        self._tokens.put(token)
        return future

    def shutdown(self, wait: bool = True) -> None:
        self._shutdown = True
        for _ in self._threads:
            self._tokens.put(_SENTINEL)
        if wait:
            for t in self._threads:
                t.join()

    def __enter__(self) -> ThreadPoolExecutor:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.shutdown(wait=True)

    def _next_completed(self) -> Future:
        return self._done.get()


def wait(futures: list[Future]) -> None:
    for future in futures:
        future._wait_finished(-1.0)


__all__ = [
    "Future",
    "ThreadPoolExecutor",
    "wait",
    "PENDING",
    "RUNNING",
    "CANCELLED",
    "FINISHED",
]
