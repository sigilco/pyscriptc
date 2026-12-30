# SPDX-License-Identifier: Apache-2.0
# Issue #2264: a host-linked island binary must initialize the exact embedded
# interpreter and run threaded island work byte-identically to CPython. The
# deterministic sort keeps the scheduling order out of the oracle.
import threading

results: list[int] = []
lock = threading.Lock()


def work(n: int) -> None:
    for _ in range(100):
        lock.acquire()
        results.append(n)
        lock.release()


ts: list[threading.Thread] = []
for i in range(3):
    t = threading.Thread(target=work, args=(i,))
    t.start()
    ts.append(t)
for t in ts:
    t.join()
print(len(results), sorted(set(results)))
