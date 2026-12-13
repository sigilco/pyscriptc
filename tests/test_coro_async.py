"""Coroutine frames (coro.py): CPython-oracle runs, fences, and IR shape.

Each sample runs under CPython and compiled; the compiled stdout must match
byte for byte. The samples cover the milestone ladder: run + nested await,
sequential awaits, the sleep timer queue, gather interleaving, and gathers
nested inside a coroutine.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.coro import AWAIT_MARKER, RESULT, SLEEP_MARKER, STATE, TASK
from pyscriptc.ir import validate_module
from pyscriptc.lower import lower_source
from pyscriptc.package import lower_directory
from pyscriptc.tirserde import dict_to_type

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
ENV.pop("PYSC_CORO", None)

ZOMBIE_REPOLL = """\
import asyncio


class Counter:
    n: int

    def __init__(self, n: int) -> None:
        self.n = n

    async def __anext__(self) -> int:
        if self.n <= 0:
            raise StopAsyncIteration()
        self.n = self.n - 1
        return self.n


class Iter:
    i: int
    n: int

    def __init__(self, n: int) -> None:
        self.i = 0
        self.n = n

    async def __anext__(self) -> int:
        if self.i >= self.n:
            raise StopAsyncIteration()
        self.i = self.i + 1
        return self.i


async def first() -> int:
    total: int = 0
    it: Counter = Counter(1)
    while True:
        try:
            v: int = await it.__anext__()
        except StopAsyncIteration:
            break
        await asyncio.sleep(0)
        total = total + v
    print(total)
    return 0


async def second() -> int:
    total: int = 0
    it: Iter = Iter(2)
    while True:
        try:
            v: int = await it.__anext__()
        except StopAsyncIteration:
            break
        total = total + v
    print(total)
    return 0


async def main() -> int:
    await first()
    await second()
    return 0


print(asyncio.run(main()))
"""

NESTED = """\
import asyncio


async def inner() -> int:
    return 7


async def outer() -> int:
    v: int = await inner()
    return v + 1


async def root() -> int:
    a: int = await outer()
    b: int = await inner()
    print("a", a, "b", b)
    return a * b


print(asyncio.run(root()))
"""

SEQUENTIAL = """\
import asyncio


async def one() -> int:
    return 1


async def two() -> int:
    return 2


async def root() -> int:
    x: int = await one()
    y: int = await two()
    print("x", x, "y", y)
    return x + y


print(asyncio.run(root()))
"""

SLEEP = """\
import asyncio


async def tick(name: str, delay: float) -> str:
    await asyncio.sleep(delay)
    print(name)
    return name


async def root() -> str:
    a: str = await tick("first", 0.03)
    b: str = await tick("second", 0.01)
    print("done", a, b)
    return b


print(asyncio.run(root()))
"""

SLEEP_RESULT = """\
import asyncio


async def root() -> str:
    x: int = await asyncio.sleep(0.0, result=42)
    y: str = await asyncio.sleep(0.0, result="abc")
    a: int = 5
    b: int = await asyncio.sleep(0.0, result=a * 2)
    await asyncio.sleep(0.0)
    print("results", x, y, b)
    return y


print(asyncio.run(root()))
"""

GATHER = """\
import asyncio


async def work(n: int) -> int:
    print("start", n)
    await asyncio.sleep(0.05)
    print("wake", n)
    return n * 10


async def root() -> int:
    r: list[int] = await asyncio.gather(work(1), work(2), work(3))
    print("gather", r[0], r[1], r[2])
    return r[0] + r[1] + r[2]


print("sum", asyncio.run(root()))
"""

MIXED = """\
import asyncio


async def tick(name: str, delay: float) -> str:
    await asyncio.sleep(delay)
    print(name)
    return name


async def chain() -> int:
    a: str = await tick("first", 0.03)
    b: str = await tick("second", 0.01)
    both: list[str] = await asyncio.gather(tick("t1", 0.04), tick("t2", 0.02))
    print("both", both[0], both[1])
    return len(a) + len(b)


async def immediate() -> int:
    return 42


async def root() -> int:
    n: int = await chain()
    m: int = await immediate()
    print("n", n, "m", m)
    return n + m


print("result", asyncio.run(root()))
"""

CONDITIONAL = """\
import asyncio


async def small(n: int) -> int:
    if n < 0:
        await asyncio.sleep(0.01)
        return -n
    return n


async def root() -> int:
    total: int = 0
    i: int = 0
    while i < 4:
        v: int = await small(i - 1)
        total += v
        i += 1
    if total > 0:
        total += await small(100)
    print("total", total)
    return total


print(asyncio.run(root()))
"""

# Distinct deadlines, one late wake: if the loop sleeps past several deadlines
# at once, they must fire in deadline order (CPython pops a timer heap), not
# in arming order.
TIMER_ORDER = """\
import asyncio


async def leaf(n: int, delay: float) -> int:
    await asyncio.sleep(delay)
    print("leaf", n)
    return n * 10


async def mid(n: int) -> int:
    first: int = await leaf(n, 0.03)
    second: int = await leaf(n + 1, 0.01)
    return first + second


async def root() -> int:
    # `gather` answers a list (issue #1278), so the annotation is a list.
    parts: list[int] = await asyncio.gather(mid(1), mid(3), leaf(9, 0.02))
    print("gather [", ",".join(str(p) for p in parts), "]")
    await asyncio.sleep(0.01)
    print("done")
    return parts[0]


run_result: int = asyncio.run(root())
print("result", run_result)
"""

# Coroutine methods (issue #178, stage A): an `async def` in a class body
# lowers like a generator method, a frame class per `Class.method`, and the
# caller awaits the frame the call returns.
METHOD = """\
import asyncio


class Worker:
    async def run(self, n: int) -> int:
        await asyncio.sleep(0.01)
        print("run", n)
        return n + 10


async def main() -> int:
    w: Worker = Worker()
    r: int = await w.run(3)
    print("got", r)
    return r


asyncio.run(main())
"""

METHOD_NESTED = """\
import asyncio


async def helper(x: int) -> int:
    await asyncio.sleep(0.01)
    return x * 2


class Worker:
    async def run(self, n: int) -> int:
        v: int = await helper(n)
        return v + 1

    async def twice(self, n: int) -> int:
        v: int = await self.run(n)
        return v * 10


async def main() -> int:
    w: Worker = Worker()
    a: int = await w.run(3)
    b: int = await w.twice(4)
    print(a, b)
    return a + b


asyncio.run(main())
"""

FENCED = """\
import asyncio


async def no_result():
    return 1


async def in_try() -> int:
    try:
        await asyncio.sleep(0.01)
        return 1
    finally:
        print("fin")


def plain_await() -> int:
    return 1


def demo() -> None:
    asyncio.sleep(0.01)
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
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    return built.stdout, expected


ASYNC_GEN_BASIC = """\
import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        yield i * 10


async def main() -> int:
    g = gen(3)
    it = g.__aiter__()
    x: int = await it.__anext__()
    print("a", x)
    y: int = await it.__anext__()
    print("b", y)
    z: int = await it.__anext__()
    print("c", z)
    try:
        w: int = await it.__anext__()
        print("d", w)
    except StopAsyncIteration:
        print("exhausted")
    return 0


print(asyncio.run(main()))
"""

ASYNC_GEN_SUSPEND = """\
import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        await asyncio.sleep(0)
        yield i * 10


async def main() -> int:
    g = gen(3)
    it = g.__aiter__()
    x: int = await it.__anext__()
    print("a", x)
    y: int = await it.__anext__()
    print("b", y)
    z: int = await it.__anext__()
    print("c", z)
    try:
        w: int = await it.__anext__()
        print("d", w)
    except StopAsyncIteration:
        print("exhausted")
    return 0


print(asyncio.run(main()))
"""

ASYNC_GEN_INTERLEAVE = """\
import asyncio
from typing import AsyncIterator


async def gen(n: int, step: int) -> AsyncIterator[int]:
    for i in range(n):
        await asyncio.sleep(0)
        yield i * step


async def drain(tag: int, n: int, step: int) -> int:
    total: int = 0
    g = gen(n, step)
    it = g.__aiter__()
    while True:
        try:
            v: int = await it.__anext__()
        except StopAsyncIteration:
            break
        total = total + v
    print("drain", tag, total)
    return total


async def main() -> int:
    a: int = await drain(1, 3, 10)
    b: int = await drain(2, 2, 100)
    return 0


print(asyncio.run(main()))
"""

ASYNC_GEN_RAISE = """\
import asyncio
from typing import AsyncIterator


async def gen() -> AsyncIterator[int]:
    yield 1
    await asyncio.sleep(0)
    raise ValueError("boom")


async def main() -> int:
    g = gen()
    it = g.__aiter__()
    x: int = await it.__anext__()
    print("got", x)
    try:
        y: int = await it.__anext__()
        print("got", y)
    except ValueError:
        print("caught")
    return 0


print(asyncio.run(main()))
"""


ASYNC_GEN_FOR = """\\
import asyncio
from typing import AsyncIterator


async def gen(n: int, step: int) -> AsyncIterator[int]:
    for i in range(n):
        await asyncio.sleep(0)
        yield i * step


async def drain(tag: int, n: int, step: int) -> int:
    total: int = 0
    async for v in gen(n, step):
        total = total + v
    print("drain", tag, total)
    return total


async def main() -> int:
    a: int = await drain(1, 3, 10)
    b: int = await drain(2, 2, 100)
    return 0


print(asyncio.run(main()))
"""


ASYNC_GEN_METHOD = """\\
import asyncio
from typing import AsyncIterator


class Source:
    n: int
    tag: int

    def __init__(self, n: int, tag: int) -> None:
        self.n = n
        self.tag = tag

    async def gen(self) -> AsyncIterator[int]:
        for i in range(self.n):
            await asyncio.sleep(0)
            yield i * self.tag


async def main() -> int:
    a = Source(2, 10)
    b = Source(3, 100)
    total: int = 0
    async for v in a.gen():
        total = total + v
    print("a", total)
    total2: int = 0
    async for v in b.gen():
        total2 = total2 + v
    print("b", total2)
    return 0


print(asyncio.run(main()))
"""


ASYNC_GEN_ATHROW = """\\
import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        yield i


async def guarded(n: int) -> AsyncIterator[int]:
    for i in range(n):
        try:
            yield i
        except ValueError:
            yield 100 + i


async def main() -> int:
    g = gen(5)
    it = g.__aiter__()
    print("first", await it.__anext__())
    try:
        await g.athrow(ValueError)
        print("no-raise")
    except ValueError:
        print("thrown-propagated")

    h = guarded(3)
    hit = h.__aiter__()
    print("g-first", await hit.__anext__())
    v: int = await h.athrow(ValueError)
    print("guarded-yield", v)

    f = gen(2)
    try:
        await f.athrow(KeyError)
        print("fresh-no-raise")
    except KeyError:
        print("fresh-thrown")
    return 0


print(asyncio.run(main()))
"""

ASYNC_GEN_ATHROW_DONE = """\\
import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        yield i


async def main() -> int:
    e = gen(1)
    eit = e.__aiter__()
    print("e-first", await eit.__anext__())
    try:
        await eit.__anext__()
    except StopAsyncIteration:
        print("exhausted")
    await e.athrow(IndexError)
    print("done-silent")
    return 0


print(asyncio.run(main()))
"""


ASYNC_GEN_ASEND = """\
import asyncio
from typing import AsyncGenerator, Optional


async def echo() -> AsyncGenerator[int, Optional[str]]:
    total: int = 0
    while True:
        word: Optional[str] = yield total
        if word is None:
            break
        total = total + len(word)


async def edge() -> AsyncGenerator[int, Optional[str]]:
    x: Optional[str] = yield 1
    print("got", x)
    y: Optional[str] = yield 2
    print("got2", y)


async def main() -> int:
    g = echo()
    print("first:", await g.__anext__())
    print("back:", await g.asend("ab"))
    print("back2:", await g.asend("cde"))
    try:
        await g.asend(None)
        print("no-stop")
    except StopAsyncIteration:
        print("stopped")

    e = edge()
    await e.__anext__()
    await e.__anext__()
    try:
        await e.__anext__()
    except StopAsyncIteration:
        pass
    try:
        await e.asend("x")
        print("exhausted-no-stop")
    except StopAsyncIteration:
        print("exhausted-stopped")

    s = edge()
    print("s-first:", await s.__anext__())
    await asyncio.sleep(0)
    print("s-second:", await s.asend("hello"))

    c = edge()
    await c.__anext__()
    print("c-send:", await c.asend("once"))
    return 0


print(asyncio.run(main()))
"""


ASYNC_GEN_ACLOSE = """\
import asyncio
from typing import AsyncGenerator


async def simple() -> AsyncGenerator[int, None]:
    yield 1
    yield 2


async def catcher() -> AsyncGenerator[int, None]:
    try:
        yield 1
    except GeneratorExit:
        print("caught-ge")


async def yielder() -> AsyncGenerator[int, None]:
    try:
        yield 1
    except GeneratorExit:
        yield 99


async def raiser() -> AsyncGenerator[int, None]:
    try:
        yield 1
    except GeneratorExit:
        raise ValueError("boom")


async def main() -> int:
    g = simple()
    await g.__anext__()
    await g.aclose()
    print("simple-closed")
    g2 = simple()
    await g2.aclose()
    print("fresh-closed")
    c = catcher()
    await c.__anext__()
    await c.aclose()
    print("catcher-closed")
    y = yielder()
    await y.__anext__()
    try:
        await y.aclose()
        print("yielder-no-error")
    except RuntimeError as re:
        print("yielder-runtime:", re)
    r = raiser()
    await r.__anext__()
    try:
        await r.aclose()
        print("raiser-no-error")
    except ValueError as ve:
        print("raiser-propagated:", ve)
    xg = simple()
    try:
        await xg.__anext__()
        await xg.__anext__()
    except StopAsyncIteration:
        pass
    await xg.aclose()
    print("exhausted-closed")
    return 0


print(asyncio.run(main()))
"""


TASKGROUP_BASIC = """\
import asyncio


async def worker(n: int) -> int:
    await asyncio.sleep(0.01)
    print("worked", n)
    return n


async def main() -> int:
    async with asyncio.TaskGroup() as tg:
        tg.create_task(worker(1))
        tg.create_task(worker(2))
        print("inside")
    print("after")
    return 0


print(asyncio.run(main()))
"""


TASKGROUP_RESULTS = """\
import asyncio


async def worker(n: int) -> int:
    await asyncio.sleep(0.01 * n)
    print("worked", n)
    return n * 10


async def main() -> int:
    async with asyncio.TaskGroup() as tg:
        t1 = tg.create_task(worker(1))
        t2 = tg.create_task(worker(3))
        print("done states", t1.done(), t2.done())
    print("after done", t1.done(), t2.done())
    print("results", t1.result(), t2.result())
    return 0


print(asyncio.run(main()))
"""


TASKGROUP_NESTED = """\
import asyncio


async def worker(n: int) -> int:
    await asyncio.sleep(0.01)
    print("worked", n)
    return n


async def main() -> int:
    async with asyncio.TaskGroup() as outer:
        outer.create_task(worker(1))
        async with asyncio.TaskGroup() as inner:
            inner.create_task(worker(2))
        print("inner done")
    print("outer done")
    return 0


print(asyncio.run(main()))
"""


def test_taskgroup_body_exception_propagates(tmp_path: Path) -> None:
    """A raise in the group body joins the children and composes (issue #1750).

    CPython wraps the body exception in the ExceptionGroup the exit raises —
    it never propagates raw. The children are cancelled before the join, so
    a worker that has not failed yet never gets to: the group carries the
    body exception alone, and the output byte-matches the oracle.
    """
    source = """\
import asyncio


async def worker(n: int) -> int:
    await asyncio.sleep(0.01)
    print("worked", n)
    return n


async def main() -> int:
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(worker(1))
            raise ValueError("body boom")
    except ExceptionGroup as eg:
        print("caught", str(eg))
        for item in eg.exceptions:
            print("item", str(item))
    print("after")
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "tg_body.py"
    path.write_text(source, encoding="utf-8")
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
            str(tmp_path / "tg_body"),
            "--run",
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    oracle = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        text=True,
    )
    assert oracle.returncode == 0, oracle.stderr
    assert built.stdout == oracle.stdout


def test_taskgroup_child_exception_propagates(tmp_path: Path) -> None:
    """A child failure joins into the ExceptionGroup CPython raises (v2).

    The join collects every child failure instead of propagating the first
    one raw: the caught group carries the failure in `.exceptions`, and the
    str is the byte-exact "unhandled errors in a TaskGroup (N sub-exceptions)"
    (issue #1750). The sibling cancel lands at discovery; the ordering window is d120.
    """
    source = """\
import asyncio


async def bad() -> int:
    await asyncio.sleep(0.01)
    raise ValueError("child boom")


async def main() -> int:
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(bad())
    except ExceptionGroup as eg:
        print("caught", str(eg))
        for item in eg.exceptions:
            print("item", str(item))
    print("after")
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "tg_child.py"
    path.write_text(source, encoding="utf-8")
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
            str(tmp_path / "tg_child"),
            "--run",
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    oracle = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        text=True,
    )
    assert oracle.returncode == 0, oracle.stderr
    assert built.stdout == oracle.stdout


def test_taskgroup_failure_cancels_the_siblings(tmp_path: Path) -> None:
    """The failing child created first cancels the slow sibling (issue #1750).

    The join discovers the failure at the first child's await and cancels
    every later sibling before joining it: the slow sibling never prints,
    matching CPython byte for byte. The reverse ordering - slow sibling
    first - is the discovery-window divergence, probed in d120.
    """
    source = """\
import asyncio


async def bad() -> int:
    await asyncio.sleep(0.01)
    raise ValueError("child boom")


async def slow() -> int:
    await asyncio.sleep(0.2)
    print("slow finished")
    return 1


async def main() -> int:
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(bad())
            tg.create_task(slow())
    except ExceptionGroup as eg:
        print("caught", str(eg))
    print("after")
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "tg_cancel.py"
    path.write_text(source, encoding="utf-8")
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
            str(tmp_path / "tg_cancel"),
            "--run",
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    oracle = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        text=True,
    )
    assert oracle.returncode == 0, oracle.stderr
    assert "slow finished" not in oracle.stdout
    assert built.stdout == oracle.stdout


def test_taskgroup_cancel_at_completion_closes_the_window(tmp_path: Path) -> None:
    """A slow sibling created BEFORE the failing child is cancelled the
    moment the failure completes, not when the join discovers it: the side
    effect past its last suspension never happens, matching CPython's abort
    byte for byte (issue #1750, the d120 discovery window).
    """
    source = """\
import asyncio


async def bad() -> int:
    await asyncio.sleep(0.01)
    raise ValueError("child boom")


async def slow() -> int:
    await asyncio.sleep(0.2)
    print("slow finished")
    return 1


async def main() -> int:
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(slow())
            tg.create_task(bad())
    except ExceptionGroup as eg:
        print("caught", str(eg))
    print("after")
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "tg_window.py"
    path.write_text(source, encoding="utf-8")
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
            str(tmp_path / "tg_window"),
            "--run",
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    oracle = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        text=True,
    )
    assert oracle.returncode == 0, oracle.stderr
    assert "slow finished" not in oracle.stdout
    assert built.stdout == oracle.stdout


def test_cancellederror_is_not_an_exception(tmp_path: Path) -> None:
    """CPython derives asyncio.CancelledError from BaseException since 3.8:
    `except Exception` must not swallow a cancellation (issue #1750).
    """
    source = """\
import asyncio


async def slow() -> int:
    await asyncio.sleep(2.0)
    return 1


async def main() -> int:
    t = asyncio.create_task(slow())
    await asyncio.sleep(0.01)
    t.cancel()
    try:
        await t
    except Exception:
        print("caught as Exception")
    except BaseException:
        print("caught as BaseException")
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "cancel_isa.py"
    path.write_text(source, encoding="utf-8")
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
            str(tmp_path / "cancel_isa"),
            "--run",
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    oracle = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        text=True,
    )
    assert oracle.returncode == 0, oracle.stderr
    assert "caught as BaseException" in oracle.stdout
    assert built.stdout == oracle.stdout


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("nested", NESTED),
        ("sequential", SEQUENTIAL),
        ("sleep", SLEEP),
        ("sleep_result", SLEEP_RESULT),
        ("gather", GATHER),
        ("mixed", MIXED),
        ("conditional", CONDITIONAL),
        ("timer_order", TIMER_ORDER),
        ("method", METHOD),
        ("method_nested", METHOD_NESTED),
        # #1737: a coroutine that completes leaves the terminal state on the
        # frame, so the loop-woken awaiter's re-poll reads done instead of
        # resuming the frame mid-body as a zombie.
        ("zombie_repoll", ZOMBIE_REPOLL),
        ("async_gen_basic", ASYNC_GEN_BASIC),
        ("async_gen_suspend", ASYNC_GEN_SUSPEND),
        ("async_gen_interleave", ASYNC_GEN_INTERLEAVE),
        ("async_gen_raise", ASYNC_GEN_RAISE),
        ("async_gen_for", ASYNC_GEN_FOR),
        ("async_gen_method", ASYNC_GEN_METHOD),
        ("async_gen_athrow", ASYNC_GEN_ATHROW),
        ("async_gen_athrow_done", ASYNC_GEN_ATHROW_DONE),
        ("async_gen_asend", ASYNC_GEN_ASEND),
        ("taskgroup_basic", TASKGROUP_BASIC),
        ("taskgroup_results", TASKGROUP_RESULTS),
        ("taskgroup_nested", TASKGROUP_NESTED),
        ("async_gen_aclose", ASYNC_GEN_ACLOSE),
    ],
)
def test_coroutine_matches_cpython(tmp_path: Path, name: str, source: str) -> None:
    got, expected = _run_both(tmp_path, name, source)
    assert expected
    assert got == expected


def test_equal_deadline_wakes_in_arm_order(tmp_path: Path) -> None:
    """A late wake past several equal deadlines fires them in arm order.

    The loop's nanosleep overshoots by scheduler granularity, so three equal
    0.05s sleeps usually become due in one pass; CPython's stable timer heap
    wakes them armed-first, and a swap-remove in the timer table must not
    reorder ties (regression: gather of equal sleeps woke 1, 3, 2)."""
    got, expected = _run_both(tmp_path, "equal_deadlines", GATHER)
    assert got == expected
    binary = tmp_path / "equal_deadlines"
    assert binary.exists()
    for _ in range(5):
        again = subprocess.run([str(binary)], capture_output=True, text=True, check=True).stdout
        assert again == expected


def test_coroutine_ir_is_plain_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_CORO", raising=False)
    module = lower_source(NESTED, "nested.py")
    assert module["fences"] == []
    validate_module(module)
    dumped = str(module)
    assert AWAIT_MARKER not in dumped
    assert SLEEP_MARKER not in dumped
    frames = {cls["name"]: cls for cls in module["classes"] if cls["name"].startswith("coro.")}
    assert set(frames) == {"coro.inner", "coro.outer", "coro.root"}
    for frame in frames.values():
        assert {m["name"] for m in frame["methods"]} == {"resume"}
        names = [field["name"] for field in frame["fields"]]
        # The run loop reads the task cell at a fixed offset: state first,
        # task second, result third.
        assert names[:3] == [STATE, TASK, RESULT]
    # The forwarder the callable cell names is a module function.
    names = {fn["name"] for fn in module["functions"]}
    assert {"coro.inner.resume", "coro.outer.resume", "coro.root.resume"} <= names


def test_coroutine_method_ir_is_plain_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_CORO", raising=False)
    module = lower_source(METHOD_NESTED, "method.py")
    assert module["fences"] == []
    validate_module(module)
    dumped = str(module)
    assert AWAIT_MARKER not in dumped
    frames = {cls["name"]: cls for cls in module["classes"] if cls["name"].startswith("coro.")}
    assert set(frames) == {"coro.helper", "coro.Worker.run", "coro.Worker.twice", "coro.main"}
    for frame in frames.values():
        assert {m["name"] for m in frame["methods"]} == {"resume"}
        names = [field["name"] for field in frame["fields"]]
        # The same fixed layout the run loop reads, function or method frame.
        assert names[:3] == [STATE, TASK, RESULT]
    # A method frame's resume cell names the same module-level forwarder
    # shape a function frame uses, so ps_loop.c cannot tell them apart.
    names = {fn["name"] for fn in module["functions"]}
    assert {"coro.helper.resume", "coro.Worker.run.resume", "coro.Worker.twice.resume", "coro.main.resume"} <= names


def test_module_without_coroutines_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    source = "def f(n: int) -> int:\n    return n + 1\n\n\nprint(f(2))\n"
    monkeypatch.setenv("PYSC_CORO", "0")
    off = lower_source(source, "plain.py")
    monkeypatch.delenv("PYSC_CORO")
    assert lower_source(source, "plain.py") == off


def test_unsupported_shapes_fence_precisely(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_CORO", raising=False)
    module = lower_source(FENCED, "fenced.py")
    got = sorted((f["span"]["line"], f["message"]) for f in module["fences"])
    assert got == [
        (4, "no_result needs a return annotation"),
        (11, "return inside try or with in a resumable is not lowered yet"),
        (21, "asyncio.sleep is only lowered inside a coroutine"),
    ]
    assert {f["code"] for f in module["fences"]} <= {"PS1001", "PS2002"}


def test_kill_switch_restores_old_fence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_CORO", "0")
    module = lower_source(NESTED, "nested.py")
    assert any(f["message"] == "await is not lowered" for f in module["fences"])


def test_kill_switch_restores_old_method_fence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_CORO", "0")
    module = lower_source(METHOD, "method.py")
    assert any(f["message"] == "AsyncFunctionDef in a class body is not lowered" for f in module["fences"])


# Package-unit coroutines (issue #178, stage B): the coroutine lives in one
# package unit, the await happens in another. The frame class and its result
# type travel through the export table, so the consumer builds a foreign plan.
PKG_MOD = """\
async def value() -> int:
    return 40


async def add(n: int) -> int:
    return n + 2
"""

PKG_USER = """\
import asyncio

from .mod import add, value


async def run() -> int:
    a: int = await value()
    b: int = await add(a)
    print("a", a, "b", b)
    return b


def drive() -> int:
    return asyncio.run(run())
"""

PKG_MAIN = """\
import asyncio

from pkg.user import run

print(asyncio.run(run()))
"""


def _run_both_package(tmp_path: Path, pkg: str, sources: dict[str, str], main: str | None) -> tuple[str, str]:
    root = tmp_path / pkg
    root.mkdir()
    (root / "__init__.py").write_text("", encoding="utf-8")
    for name, source in sources.items():
        (root / f"{name}.py").write_text(source, encoding="utf-8")
    source_root = tmp_path
    if main is not None:
        (source_root / "main.py").write_text(main, encoding="utf-8")
        cpython = source_root
        compile_dir: Path = source_root
    else:
        cpython = source_root / pkg
        compile_dir = root
    expected = subprocess.run(
        [sys.executable, "-m", f"{pkg}.user"] if main is None else [sys.executable, str(source_root / "main.py")],
        cwd=cpython if main is None else cpython,
        capture_output=True,
        text=True,
        check=True,
        env={**ENV, "PYTHONPATH": str(cpython)},
    ).stdout
    built = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(compile_dir), "--run", "-o", str(tmp_path / "out")],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    return built.stdout, expected


def test_package_coroutine_cross_module_await_runs(tmp_path: Path) -> None:
    """Stage B: a coroutine awaited from another package unit matches CPython."""
    got, expected = _run_both_package(tmp_path, "pkg", {"mod": PKG_MOD, "user": PKG_USER}, PKG_MAIN)
    assert expected == "a 40 b 42\n42\n"
    assert got == expected


def test_package_coroutine_library_entry_runs(tmp_path: Path) -> None:
    """The same shape compiled as a library package, driven through --call.

    The `--call` entry is the sync driver: a bare `--call` of a coroutine
    returns the frame, which the process entry cannot print (the honest
    boundary for today; awaiting it is the lowered path)."""
    root = tmp_path / "pkg"
    root.mkdir()
    (root / "__init__.py").write_text("", encoding="utf-8")
    (root / "mod.py").write_text(PKG_MOD, encoding="utf-8")
    (root / "user.py").write_text(PKG_USER, encoding="utf-8")
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(root),
            "--run",
            "--call",
            "pkg.user.drive",
            "-o",
            str(tmp_path / "out"),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    assert built.stdout == "a 40 b 42\n42\n"


def test_package_coroutine_ir_carries_foreign_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """The consumer's cross-module await lowers through the export table.

    The defining module keeps the frame class and the wrapper; the consumer
    only polls. Its await marker names the foreign frame, and the plan the
    consumer builds carries the exported result type (`int` here).
    """
    monkeypatch.delenv("PYSC_CORO", raising=False)
    module, _ = _lower_stageb()
    assert module["fences"] == []
    validate_module(module)
    names = {fn["name"] for fn in module["functions"]}
    assert {"pkg.mod.value", "coro.value.resume", "pkg.user.run", "coro.run.resume"} <= names
    frames = {cls["name"]: cls for cls in module["classes"] if cls["name"].startswith("coro.")}
    assert set(frames) == {"coro.value", "coro.add", "coro.run"}
    # The consumer's await never emits a raw marker into the IR.
    assert AWAIT_MARKER not in json.dumps(module)
    # The awaited foreign frame travels in the resume body as a local typed
    # as the exporting module's frame class, and the result local carries the
    # exported result type.
    resume = next(meth for meth in frames["coro.run"]["methods"] if meth["name"] == "resume")
    locals_ = {local["name"]: dict_to_type(local["type"]) for local in resume["locals"]}
    assert locals_[".ps_aw_1"].kind == "class" and locals_[".ps_aw_1"].name == "coro.value"
    assert locals_[".ps_awv_1"].kind == "int"


def _lower_stageb():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "pkg"
        root.mkdir()
        (root / "__init__.py").write_text("", encoding="utf-8")
        (root / "mod.py").write_text(PKG_MOD, encoding="utf-8")
        (root / "user.py").write_text(PKG_USER, encoding="utf-8")
        return lower_directory(root)


def test_method_frame_with_lowers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_CORO", raising=False)
    source = """\
import asyncio


class Worker:
    async def run(self, n: int) -> int:
        with open("f") as fh:
            await asyncio.sleep(0.01)
        return n


def main() -> None:
    print("ok")
"""
    module = lower_source(source, "with_method.py")
    assert module["fences"] == []
    validate_module(module)
    frame = next(cls for cls in module["classes"] if cls["name"] == "coro.Worker.run")
    assert any(method["name"] == "resume" for method in frame["methods"])


# --- await inside try/except/finally (issue #164) ----------------------------

ASYNC_TRY = """\
import asyncio


async def child() -> int:
    print("child")
    return 5


async def guarded() -> int:
    v: int = 0
    try:
        v = await child()
        await asyncio.sleep(0.01)
    finally:
        print("fin")
    return v


async def in_handler() -> int:
    try:
        raise ValueError("boom")
    except ValueError as e:
        print("caught", str(e))
        v: int = await child()
        print("awaited", v)
    return 1


async def main() -> int:
    print("guarded", await guarded())
    print("handler", await in_handler())
    return 1


print(asyncio.run(main()))
"""


def test_coroutine_try_matches_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "async_try", ASYNC_TRY)
    assert expected
    assert got == expected


def test_coroutine_try_ir_is_plain_classes() -> None:
    module = lower_source(ASYNC_TRY, "async_try.py")
    assert module["fences"] == []
    validate_module(module)
    assert AWAIT_MARKER not in json.dumps(module)


# --- stage C: await inside try/with and the child's failure (issue #337) -----

ASYNC_WITH = """\
import asyncio


async def child() -> int:
    await asyncio.sleep(0.01)
    print("child")
    return 5


async def in_with() -> int:
    with open("with.txt", "w") as fh:
        v: int = await child()
        print("inside", v)
    return v


async def in_with_and_try() -> int:
    try:
        with open("with.txt", "w") as fh:
            v: int = await child()
            print("inside", v)
    finally:
        print("fin")
    return v


async def main() -> int:
    print("with", await in_with())
    print("both", await in_with_and_try())
    return 1


print(asyncio.run(main()))
"""


ASYNC_FAILURE = """\
import asyncio


async def boom() -> int:
    await asyncio.sleep(0.01)
    print("boom")
    raise ValueError("late")


async def caught() -> int:
    try:
        await boom()
    except ValueError as e:
        print("caught", str(e))
    return 1


async def caught_in_finally() -> int:
    try:
        try:
            await boom()
        finally:
            print("inner fin")
    except ValueError as e:
        print("caught", str(e))
    return 1


async def uncaught() -> int:
    await boom()
    return 0


async def main() -> int:
    print("caught", await caught())
    print("finally", await caught_in_finally())
    try:
        await uncaught()
    except ValueError as e:
        print("outer caught", str(e))
    return 1


print(asyncio.run(main()))
"""


def test_coroutine_with_matches_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "async_with", ASYNC_WITH)
    assert expected
    assert got == expected


def test_coroutine_failure_matches_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "async_failure", ASYNC_FAILURE)
    assert expected
    assert got == expected


def test_coroutine_with_ir_is_plain_classes() -> None:
    module = lower_source(ASYNC_WITH, "async_with.py")
    assert module["fences"] == []
    validate_module(module)
    assert AWAIT_MARKER not in json.dumps(module)


def test_the_await_polls_through_the_loop() -> None:
    """The await goes through the loop's poll, not a direct resume call.

    The poll is what carries a child's failure back to the awaiter, so the
    IR names the loop's poll and not the child's resume method.
    """
    module = lower_source(ASYNC_FAILURE, "async_failure.py")
    assert module["fences"] == []
    blob = json.dumps(module)
    assert "ps_await_poll" in blob
    assert "ps_await_raise" in blob


def test_a_child_that_fails_does_not_kill_the_process() -> None:
    """A child that raises after a suspension reaches the awaiter.

    The child runs on the loop's stack once it suspends, so its exception
    has no handler below it: the loop parks it and the awaiter re-raises it.
    Without that, the exception unwound through the loop and the process
    died, so a `try` around the await never saw it.
    """
    module = lower_source(ASYNC_FAILURE, "async_failure.py")
    assert module["fences"] == []
    validate_module(module)


def test_the_with_shape_no_longer_fences() -> None:
    """`await` inside a `with` lowers: the with desugars into a try.

    The generator side keeps its fence: a `yield` inside a `with` is still
    issue #164's scope.
    """
    source = """\
import asyncio


async def in_with() -> int:
    with open("f") as fh:
        await asyncio.sleep(0.01)
    return 1
"""
    module = lower_source(source, "with_ok.py")
    assert module["fences"] == []
    validate_module(module)


UNCAUGHT = """\
import asyncio


async def boom() -> int:
    await asyncio.sleep(0.01)
    raise ValueError("late")


async def main() -> int:
    await boom()
    return 0


print(asyncio.run(main()))
"""


def test_an_uncaught_child_failure_is_reported(tmp_path: Path) -> None:
    """A child that fails with no handler does not vanish.

    The child runs on the loop's stack, so its exception has nowhere to
    unwind to. The loop reports it and leaves, the way an exception that
    reaches the top of the program does: before this, the failure was
    swallowed and the program exited 0.
    """
    path = tmp_path / "uncaught.py"
    path.write_text(UNCAUGHT, encoding="utf-8")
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
            "--run",
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 1
    assert "ValueError: late" in built.stderr


def test_debug_rt_layer_keeps_output_byte_identical(tmp_path: Path) -> None:
    """The runtime invariant layer (#1746) activates with PS_DEBUG_RT=1 and
    must not change a correct program's output: the same binary runs clean
    with the assertions watching."""
    path = tmp_path / "dbg.py"
    path.write_text(ZOMBIE_REPOLL, encoding="utf-8")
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
            str(tmp_path / "dbg"),
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    env = dict(ENV)
    env["PS_DEBUG_RT"] = "1"
    ran = subprocess.run([str(tmp_path / "dbg")], env=env, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == expected
