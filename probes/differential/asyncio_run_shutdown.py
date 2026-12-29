# SPDX-License-Identifier: Apache-2.0
"""asyncio.run cancels outstanding tasks after the root completes."""

import asyncio


async def orphan() -> None:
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
