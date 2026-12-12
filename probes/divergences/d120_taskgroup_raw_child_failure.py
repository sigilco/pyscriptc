# SPDX-License-Identifier: Apache-2.0
# Divergence D120: a child task failure inside a TaskGroup propagates raw out
# of the group exit instead of aggregating. CPython collects the failure into
# an ExceptionGroup - so a plain `except ValueError` does not catch it and the
# program crashes - while the lowered surface re-raises the first child
# exception out of the join, so the except clause runs. The sibling cancel
# and the remaining joins are likewise absent in the v1 surface (issue #1750).
import asyncio


async def bad() -> int:
    await asyncio.sleep(0.01)
    raise ValueError("child boom")


async def main() -> int:
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(bad())
    except ValueError as exc:
        print("caught", exc)
    return 0


asyncio.run(main())
