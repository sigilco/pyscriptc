# SPDX-License-Identifier: Apache-2.0
# Divergence D120: a child failure inside a TaskGroup does not cancel the
# siblings. CPython's exit join aborts the still-running tasks, so the slow
# sibling never finishes; the lowered surface awaits every child in creation
# order, so the sibling runs out before the group raises. The aggregation
# itself is exact since the v2 join: the ExceptionGroup's message and items
# byte-match (issue #1750).
import asyncio


async def bad() -> int:
    raise ValueError("fast boom")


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
    return 0


asyncio.run(main())
