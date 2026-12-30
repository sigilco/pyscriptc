# SPDX-License-Identifier: Apache-2.0
"""Tasks created behind the asyncio.run stop callback never start."""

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
    _t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
