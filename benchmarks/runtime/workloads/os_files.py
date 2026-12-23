"""os.makedirs, open/write, stat, listdir, and getenv."""

import io
import os
import posixpath


def bench(n: int) -> int:
    root: str = "/tmp/pyscriptc-bench-os"
    if not posixpath.isdir(root):
        os.makedirs(root)
    # The scratch dir is pid-scoped and the listdir target reads only content
    # the workload itself created: the shared fixed path raced parallel
    # xdist workers and leftover state (one side listed mid-creation), and
    # len(os.getenv("PATH")) read ambient environment state - the oracle and
    # the binary run at different times under different harnesses, so small
    # numeric diffs flaked the lane (#2452). The getenv coverage survives
    # deterministically: a self-set variable answers the hit path and an
    # unset variable answers the fallback, identical on both sides.
    scratch: str = root + "/" + str(os.getpid())
    if not posixpath.isdir(scratch):
        os.makedirs(scratch)
    path: str = scratch + "/note.txt"
    total: int = 0
    i: int = 0
    while i < n:
        handle: io.StringIO = open(path, "w")  # type: ignore[assignment]
        wrote: int = handle.write("hi")
        handle.close()
        info: os.stat_result = os.stat(path)
        total = total + wrote + info.st_size
        i = i + 1
    names: list[str] = os.listdir(scratch)
    os.environ["PYSC_BENCH_OS"] = "bench"
    hit: str | None = os.getenv("PYSC_BENCH_OS")
    miss: str | None = os.getenv("PYSC_BENCH_OS_UNSET", "fallback")
    return total + len(names) + len(hit or "") + len(miss or "")
