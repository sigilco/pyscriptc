# SPDX-License-Identifier: Apache-2.0
# Divergence D120: the TaskGroup cancels the siblings of a failed child when
# the join discovers the failure, not when the failing child finishes. This
# probe creates the slow sibling first: the join is still awaiting it when
# the fast child fails, so the sibling runs out where CPython aborts it.
# Created the other way around the cancel lands in time and the output
# byte-matches (the aggregation itself is exact either way: the
# ExceptionGroup's message, count and items, issue #1750).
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
