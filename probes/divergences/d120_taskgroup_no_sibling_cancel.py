# SPDX-License-Identifier: Apache-2.0
# Divergence D120: a cancelled task stops at its next step without the
# CancelledError raising inside its frame, so an `except CancelledError`
# in the cancelled sibling does not run where CPython delivers the
# exception at the suspension point. The cancel itself is exact: the
# sibling never runs past its next suspension in either shape (the
# discovery window closed with cancel-at-completion, issue #1750), and
# the group's message, count and items byte-match.
import asyncio


async def bad() -> int:
    raise ValueError("fast boom")


async def slow() -> int:
    try:
        await asyncio.sleep(0.2)
        print("slow finished")
    except asyncio.CancelledError:
        print("slow cancelled")
        raise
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
