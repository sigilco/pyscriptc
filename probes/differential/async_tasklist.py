"""Fan out over a list of tasks: iterate and await each in turn (issue #1791)."""

from __future__ import annotations

import asyncio


async def work(n: int) -> int:
    await asyncio.sleep(0.001)
    return n * 3


async def main() -> int:
    tasks: list[asyncio.Task[int]] = []
    for i in range(4):
        tasks.append(asyncio.create_task(work(i)))
    total = 0
    for t in tasks:
        total += await t
    print("total", total)
    print("count", len(tasks))
    return 0


print(asyncio.run(main()))
