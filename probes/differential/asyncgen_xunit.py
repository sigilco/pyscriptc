"""Cross-unit async generators: frames through `AsyncIterator[T]` parameters (issue #181)."""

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
    a = asyncio.create_task(drain("a", gen("a", 2)))
    b = asyncio.create_task(drain("b", gen("b", 2)))
    print("totals", await a, await b)
    return 0


print(asyncio.run(main()))
