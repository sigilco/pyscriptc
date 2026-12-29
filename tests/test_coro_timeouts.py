"""Timeouts and cancellation (issue #179, stage D2): `asyncio.wait_for` and the
task cancel surface.

`wait_for` runs the awaited coroutine as a task under a deadline: the deadline
fires first, the loop cancels the task and the awaiting frame raises
TimeoutError. `task.cancel()` asks a task to stop; the cancellation is
delivered at the task's next step, so `done()` and `cancelled()` read False
until then, and a task someone awaits raises CancelledError in the awaiting
frame.

Each sample runs under CPython and compiled; the compiled stdout must match
byte for byte.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.ir import validate_module
from pyscriptc.lower import lower_source

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
ENV.pop("PYSC_CORO", None)

# The deadline wins over a slow coroutine.
TIMEOUT = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(2.0)
    return 5


async def main() -> int:
    try:
        v: int = await asyncio.wait_for(slow(), 0.05)
        print("got", v)
    except TimeoutError:
        print("timed out")
    return 1


print(asyncio.run(main()))
"""

# The coroutine wins over a generous deadline.
FAST = """\
import asyncio


async def quick() -> int:
    await asyncio.sleep(0.01)
    return 9


async def main() -> int:
    try:
        v: int = await asyncio.wait_for(quick(), 1.0)
        print("got", v)
    except TimeoutError:
        print("timed out")
    return 1


print(asyncio.run(main()))
"""

# An uncaught TimeoutError propagates out of asyncio.run.
UNCAUGHT = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(2.0)
    return 5


async def main() -> int:
    v: int = await asyncio.wait_for(slow(), 0.05)
    print("got", v)
    return 1


print(asyncio.run(main()))
"""

# A zero timeout times out before the coroutine runs; a finished coroutine
# meets any deadline.
ZERO = """\
import asyncio


async def quick() -> int:
    return 7


async def slow() -> int:
    await asyncio.sleep(5.0)
    return 9


async def main() -> int:
    a: int = await asyncio.wait_for(quick(), 1.0)
    print("a", a)
    try:
        b: int = await asyncio.wait_for(slow(), 0.0)
        print("b", b)
    except TimeoutError:
        print("b timed out")
    return 1


print(asyncio.run(main()))
"""

# A negative timeout is an immediate timeout, even on a task the caller
# already holds.
NEGATIVE = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(0.2)
    return 9


async def main() -> int:
    try:
        v: int = await asyncio.wait_for(slow(), -1.0)
        print("got", v)
    except TimeoutError:
        print("timed out")
    return 1


print(asyncio.run(main()))
"""

# wait_for on a task handle: the deadline applies to the task the caller
# holds, and the expiry cancels it.
TASK_DEADLINE = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(5.0)
    return 9


async def main() -> int:
    t: asyncio.Task[int] = asyncio.create_task(slow())
    await asyncio.sleep(0.01)
    try:
        v: int = await asyncio.wait_for(t, 0.05)
        print("got", v)
    except TimeoutError:
        print("timed out")
    print("cancelled:", t.cancelled())
    return 1


print(asyncio.run(main()))
"""

# cancel() returns True once and False on a second cancel or a done task.
CANCEL_RET = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(1.0)
    return 5


async def main() -> int:
    t: asyncio.Task[int] = asyncio.create_task(slow())
    await asyncio.sleep(0.01)
    print("cancel:", t.cancel())
    print("again:", t.cancel())
    print("cancelled:", t.cancelled())
    return 1


print(asyncio.run(main()))
"""

# The lifecycle: the cancel is pending until it is delivered, then the task
# reads done and cancelled.
CANCEL_LIFECYCLE = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(1.0)
    return 5


async def main() -> int:
    t: asyncio.Task[int] = asyncio.create_task(slow())
    await asyncio.sleep(0.01)
    print("cancel:", t.cancel())
    print("done:", t.done())
    print("cancelled:", t.cancelled())
    await asyncio.sleep(0.01)
    print("done after:", t.done())
    print("cancelled after:", t.cancelled())
    return 1


print(asyncio.run(main()))
"""

# `asyncio.run` cancels an outstanding task once the root completes. The
# task gets its first step first because it was already queued when the root
# finished, then shutdown cancellation lands at its sleep.
RUN_SHUTDOWN_CANCEL = """\
import asyncio


async def orphan() -> None:
    try:
        await asyncio.sleep(2.0)
    except asyncio.CancelledError:
        print("cancelled")
        raise


async def main() -> int:
    t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
"""

# A task that absorbs shutdown cancellation still finishes before the run
# returns: asyncio.run waits for the cancellation cleanup it started.
RUN_SHUTDOWN_SWALLOW = """\
import asyncio


async def orphan() -> None:
    try:
        await asyncio.sleep(2.0)
    except asyncio.CancelledError:
        print("swallowed")


async def main() -> int:
    t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
"""

# Shutdown cancellation does not kill the worker behind `to_thread`: the
# awaiting task ends cancelled, while asyncio.run still waits for the worker
# to finish before returning.
RUN_SHUTDOWN_TO_THREAD = """\
import asyncio
import time


def work() -> int:
    time.sleep(0.2)
    print("worker done")
    return 3


async def orphan() -> None:
    try:
        v: int = await asyncio.to_thread(work)
        print("got", v)
    except asyncio.CancelledError:
        print("cancelled")
        raise


async def main() -> int:
    t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
"""

# Cleanup can create a new task while shutdown is draining. That late task
# may start, but it is not part of the shutdown gather: the run still exits
# after the original cleanup tasks finish instead of waiting for its timer.
RUN_SHUTDOWN_LATE_TASK = """\
import asyncio


async def extra() -> None:
    print("extra started")
    await asyncio.sleep(2.0)
    print("extra after")


async def orphan() -> None:
    try:
        await asyncio.sleep(2.0)
    except asyncio.CancelledError:
        asyncio.create_task(extra())
        print("cancelled")
        raise


async def main() -> int:
    t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
"""

# The pre-shutdown drain is closed at the instant the root completes. A task
# the already-queued orphan creates is behind CPython's stop callback, so it
# is cancelled before its first step instead of printing.
RUN_SHUTDOWN_GENERATION = """\
import asyncio


async def extra() -> None:
    print("extra started")


async def orphan() -> None:
    print("orphan started")
    asyncio.create_task(extra())
    try:
        await asyncio.sleep(2.0)
    except asyncio.CancelledError:
        print("cancelled")
        raise


async def main() -> int:
    t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
"""

# A root task parked on a primitive with no event rows is a live deadlock,
# not a completed run. The test runs this shape under a timeout below.
ROOT_PARKED = """\
import asyncio


async def main() -> int:
    ev: asyncio.Event = asyncio.Event()
    await ev.wait()
    return 0


print(asyncio.run(main()))
"""

# A task cancelled before its first step never runs its body.
CANCEL_BEFORE_RUN = """\
import asyncio


async def never() -> int:
    await asyncio.sleep(5.0)
    print("never runs")
    return 1


async def main() -> int:
    t: asyncio.Task[int] = asyncio.create_task(never())
    c1: bool = t.cancel()
    d1: bool = t.done()
    print("cancel:", c1, "done:", d1)
    print("cancelled:", t.cancelled())
    return 1


print(asyncio.run(main()))
"""

# Awaiting a cancelled task raises CancelledError in the awaiting frame.
AWAIT_CANCELLED = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(1.0)
    return 5


async def main() -> int:
    t: asyncio.Task[int] = asyncio.create_task(slow())
    await asyncio.sleep(0.01)
    t.cancel()
    try:
        v: int = await t
        print("got", v)
    except asyncio.CancelledError:
        print("caught cancelled")
    return 1


print(asyncio.run(main()))
"""


def _run_both(tmp_path: Path, name: str, source: str) -> tuple[str, str]:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    expected = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True).stdout
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / name),
            "--run",
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    return built.stdout, expected


# The deadline's cancellation throws into the task's own handler (the
# in-frame delivery): the handler runs, the re-raise ends the task
# cancelled, and the awaiter still reads the timeout.
DELIVERY = """\
import asyncio


async def slow() -> None:
    try:
        await asyncio.sleep(10.0)
    except asyncio.CancelledError:
        print("slow sees cancel")
        raise


async def main() -> None:
    try:
        await asyncio.wait_for(slow(), 0.05)
    except TimeoutError:
        print("timed out")


asyncio.run(main())
"""

# The task absorbs the deadline's cancellation and completes normally:
# wait_for returns instead of raising, CPython's swallow shape.
SWALLOW = """\
import asyncio


async def stubborn() -> str:
    out = "ran out"
    try:
        await asyncio.sleep(10.0)
    except asyncio.CancelledError:
        out = "swallowed"
    return out


async def main() -> None:
    try:
        v: str = await asyncio.wait_for(stubborn(), 0.05)
        print("returned", v)
    except TimeoutError:
        print("timed out")


asyncio.run(main())
"""


# `asyncio.timeout` over a slow body: the deadline's cancellation delivers
# into the body and the context converts it to TimeoutError (issue #1813).
TIMEOUT_CTX = """\
import asyncio


async def main() -> None:
    try:
        async with asyncio.timeout(0.05):
            await asyncio.sleep(10.0)
    except TimeoutError:
        print("timed out")


asyncio.run(main())
"""

# The body inside the timeout completes within the deadline.
TIMEOUT_FAST = """\
import asyncio


async def main() -> None:
    async with asyncio.timeout(1.0):
        await asyncio.sleep(0.01)
        print("completed in time")


asyncio.run(main())
"""

# Nested timeouts: the inner fires, the outer survives.
TIMEOUT_NESTED = """\
import asyncio


async def main() -> None:
    try:
        async with asyncio.timeout(1.0):
            try:
                async with asyncio.timeout(0.05):
                    await asyncio.sleep(10.0)
            except TimeoutError:
                print("inner timed out")
        print("outer survives")
    except TimeoutError:
        print("outer timed out")


asyncio.run(main())
"""

# An outer cancel inside the body is not the timeout's own: it propagates
# as CancelledError, never converting.
TIMEOUT_OUTER_CANCEL = """\
import asyncio


async def worker() -> None:
    try:
        async with asyncio.timeout(5.0):
            await asyncio.sleep(10.0)
    except TimeoutError:
        print("wrongly converted")
    except asyncio.CancelledError:
        print("outer cancel propagates")
        raise


async def main() -> None:
    t = asyncio.create_task(worker())
    await asyncio.sleep(0.05)
    t.cancel()
    try:
        await t
    except asyncio.CancelledError:
        print("task cancelled")


asyncio.run(main())
"""

# The canonical composition: a timeout around a whole task group. The
# deadline cancels the joining task, not any child — the join's absorb
# passes it through, and the conversion fires (issue #1813).
TIMEOUT_OVER_GROUP = """\
import asyncio


async def slow() -> None:
    await asyncio.sleep(10.0)


async def fast() -> None:
    await asyncio.sleep(0.01)


async def main() -> None:
    try:
        async with asyncio.timeout(0.05):
            async with asyncio.TaskGroup() as tg:
                tg.create_task(slow())
                tg.create_task(fast())
    except TimeoutError:
        print("timeout over the group")
    except ExceptionGroup as eg:
        print("group:", len(eg.exceptions))


asyncio.run(main())
"""

# `timeout_at` with an absolute deadline.
TIMEOUT_AT = """\
import asyncio
import time


async def main() -> None:
    try:
        async with asyncio.timeout_at(time.monotonic() + 0.05):
            await asyncio.sleep(10.0)
    except TimeoutError:
        print("timeout_at fired")


asyncio.run(main())
"""


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("timeout", TIMEOUT),
        ("fast", FAST),
        ("zero", ZERO),
        ("negative", NEGATIVE),
        ("task_deadline", TASK_DEADLINE),
        ("cancel_ret", CANCEL_RET),
        ("cancel_lifecycle", CANCEL_LIFECYCLE),
        ("cancel_before_run", CANCEL_BEFORE_RUN),
        ("await_cancelled", AWAIT_CANCELLED),
        ("run_shutdown_cancel", RUN_SHUTDOWN_CANCEL),
        ("run_shutdown_swallow", RUN_SHUTDOWN_SWALLOW),
        ("run_shutdown_to_thread", RUN_SHUTDOWN_TO_THREAD),
        ("run_shutdown_late_task", RUN_SHUTDOWN_LATE_TASK),
        ("run_shutdown_generation", RUN_SHUTDOWN_GENERATION),
        ("delivery", DELIVERY),
        ("swallow", SWALLOW),
        ("timeout_ctx", TIMEOUT_CTX),
        ("timeout_fast", TIMEOUT_FAST),
        ("timeout_nested", TIMEOUT_NESTED),
        ("timeout_outer_cancel", TIMEOUT_OUTER_CANCEL),
        ("timeout_at", TIMEOUT_AT),
        ("timeout_over_group", TIMEOUT_OVER_GROUP),
    ],
)
def test_wait_for_matches_cpython(tmp_path: Path, name: str, source: str) -> None:
    got, expected = _run_both(tmp_path, name, source)
    assert expected
    assert got == expected


def test_parked_root_does_not_complete_the_run(tmp_path: Path) -> None:
    """An empty event-source table is not a completed asyncio.run: the root
    task is still parked, so the binary stays inside the run until the test
    kills it."""
    path = tmp_path / "root_parked.py"
    path.write_text(ROOT_PARKED, encoding="utf-8")
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / "root_parked"),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    try:
        subprocess.run([str(tmp_path / "root_parked")], capture_output=True, text=True, timeout=0.5)
    except subprocess.TimeoutExpired:
        return
    raise AssertionError("asyncio.run returned while its root task was still parked")


def test_uncaught_timeout_names_the_error(tmp_path: Path) -> None:
    """An uncaught TimeoutError exits 1 naming the error, like CPython."""
    path = tmp_path / "uncaught.py"
    path.write_text(UNCAUGHT, encoding="utf-8")
    expected = subprocess.run([sys.executable, str(path)], capture_output=True, text=True)
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / "uncaught"),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(tmp_path / "uncaught")], capture_output=True, text=True)
    assert ran.returncode == expected.returncode == 1
    assert ran.stderr.strip().endswith("TimeoutError")


def test_wait_for_ir_is_a_marker() -> None:
    """`wait_for` lowers to the deadline suspension over a task, no fence.

    The coro pass consumes the marker (like the task-await marker), so the
    IR only shows the runtime calls the expansion emits.
    """
    module = lower_source(FAST, "fast.py")
    assert module["fences"] == []
    validate_module(module)
    text = json.dumps(module)
    assert "ps_task_wait_for" in text
    assert "ps_task_wait_outcome" in text
    assert "ps_task_new" in text


def test_cancelled_error_matches_through_the_reserved_code() -> None:
    """`except asyncio.CancelledError` matches the runtime's reserved code."""
    module = lower_source(AWAIT_CANCELLED, "await_cancelled.py")
    assert module["fences"] == []
    validate_module(module)
    text = json.dumps(module)
    assert "CancelledError" in text
    assert "ps_task_await" in text
