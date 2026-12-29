# SPDX-License-Identifier: Apache-2.0
"""asyncio.run waits for a to_thread worker after cancelling its awaiter."""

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
    _t: asyncio.Task[None] = asyncio.create_task(orphan())
    print("root done")
    return 0


print(asyncio.run(main()))
