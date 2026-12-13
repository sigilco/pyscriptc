"""Cross-unit async generators (issue #181): `AsyncIterator[T]` parameters.

An async generator frame crosses a function boundary through an
`AsyncIterator[T]`/`AsyncIterable[T]`/`AsyncGenerator[T, S]` annotation: the
frame itself is the value (lazy asynchronous production — there is no eager
cursor like the sync `Iterator[T]` materialization), and the synthetic
protocol type declares exactly the prefix every async generator frame pins,
so the consumer drives it through the generic runtime poll. Each sample runs
under CPython and compiled; the compiled stdout must match byte for byte.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from pyscriptc.ir import validate_module
from pyscriptc.lower import lower_source

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
ENV.pop("PYSC_CORO", None)

# The drain shape: a generator passed into an `AsyncIterator[int]` parameter,
# consumed by `async for` inside the callee.
DRAIN = """\
from __future__ import annotations

import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        await asyncio.sleep(0.001)
        yield i * 2


async def drain(it: AsyncIterator[int]) -> int:
    total = 0
    async for v in it:
        total += v
    return total


async def main() -> int:
    print("total", await drain(gen(4)))
    return 0


print(asyncio.run(main()))
"""

# Concurrent drains interleave: the frame is lazy across the boundary — an
# eager materialization would print one drain's items before the other's.
INTERLEAVE = """\
from __future__ import annotations

import asyncio
from typing import AsyncIterator


async def gen(tag: str, n: int) -> AsyncIterator[str]:
    for i in range(n):
        await asyncio.sleep(0.001)
        yield f"{tag}{i}"


async def drain(name: str, it: AsyncIterator[str]) -> int:
    total = 0
    async for v in it:
        print("got", name, v)
        total += 1
    return total


async def main() -> int:
    a = asyncio.create_task(drain("a", gen("a", 3)))
    b = asyncio.create_task(drain("b", gen("b", 3)))
    ra = await a
    rb = await b
    print("totals", ra, rb)
    return 0


print(asyncio.run(main()))
"""

# The protocol type composes through every position: the `AsyncGenerator[T, S]`
# spelling, a pass-through forwarder returning the parameter, an annotated
# local, and a plain function returning the frame under the annotation.
POSITIONS = """\
from __future__ import annotations

import asyncio
from typing import AsyncGenerator, AsyncIterator


async def gen(n: int) -> AsyncGenerator[int, None]:
    for i in range(n):
        yield i * i


async def forward(it: AsyncIterator[int]) -> AsyncIterator[int]:
    return it


def make(n: int) -> AsyncIterator[int]:
    return gen(n)


async def drain(it: AsyncIterator[int]) -> int:
    total = 0
    async for v in it:
        total += v
    return total


async def main() -> int:
    x: AsyncIterator[int] = gen(3)
    print("first", await drain(x))
    print("forwarded", await drain(await forward(gen(2))))
    print("made", await drain(make(4)))
    return 0


print(asyncio.run(main()))
"""

# `await it.__anext__()` manual draining: the protocol methods are the
# identity on the frame, and StopAsyncIteration ends the drain.
MANUAL_ANEXT = """\
from __future__ import annotations

import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        yield i + 1


async def drain(it: AsyncIterator[int]) -> int:
    total = 0
    while True:
        try:
            v = await it.__anext__()
        except StopAsyncIteration:
            break
        total += v
    return total


async def main() -> int:
    print("total", await drain(gen(4)))
    return 0


print(asyncio.run(main()))
"""

# A yield-type mismatch is a compile-time error, not a wrong answer.
MISMATCH = """\
from __future__ import annotations

import asyncio
from typing import AsyncIterator


async def gen(n: int) -> AsyncIterator[str]:
    for i in range(n):
        yield f"x{i}"


async def drain(it: AsyncIterator[int]) -> int:
    total = 0
    async for v in it:
        total += v
    return total


async def main() -> int:
    print(await drain(gen(3)))
    return 0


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


def test_drain_matches_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "xunit_drain", DRAIN)
    assert expected
    assert got == expected


def test_interleaved_drains_match_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "xunit_interleave", INTERLEAVE)
    assert expected
    assert got == expected


def test_every_position_matches_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "xunit_positions", POSITIONS)
    assert expected
    assert got == expected


def test_manual_anext_matches_cpython(tmp_path: Path) -> None:
    got, expected = _run_both(tmp_path, "xunit_anext", MANUAL_ANEXT)
    assert expected
    assert got == expected


def test_the_protocol_type_has_no_fence() -> None:
    module = lower_source(DRAIN, "xunit_drain.py")
    assert module["fences"] == []
    validate_module(module)


def test_a_yield_mismatch_fences() -> None:
    module = lower_source(MISMATCH, "xunit_mismatch.py")
    assert any(fence["code"] == "PS1003" for fence in module["fences"])
