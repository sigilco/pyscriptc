# SPDX-License-Identifier: Apache-2.0
"""Timer order stays stable across several virtual-clock-sized sleeps."""

import asyncio


async def delayed(n: int, delay: float) -> None:
    await asyncio.sleep(delay)
    print("done", n)


async def main() -> int:
    first: asyncio.Task[None] = asyncio.create_task(delayed(1, 0.03))
    second: asyncio.Task[None] = asyncio.create_task(delayed(2, 0.01))
    third: asyncio.Task[None] = asyncio.create_task(delayed(3, 0.02))
    await first
    await second
    await third
    return 0


print(asyncio.run(main()))
