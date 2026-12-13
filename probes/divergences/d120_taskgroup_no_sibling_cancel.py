# SPDX-License-Identifier: Apache-2.0
# Divergence D120: the cancellation delivery byte-matches — the throw
# lands in the innermost frame of the await chain, the handlers run up
# the chain, a swallowed cancel completes normally, a re-cancel after the
# swallow delivers again. The probe pins the exact shape so a regression
# in the delivery shows here: the residual seam (uncancel counting) is a
# fence, not a silent divergence.
import asyncio


async def slow() -> int:
    try:
        await asyncio.sleep(0.2)
        print("slow finished")
    except asyncio.CancelledError:
        print("slow cancelled")
        raise
    return 1


async def bad() -> int:
    raise ValueError("fast boom")


async def main() -> int:
    try:
        async with asyncio.TaskGroup() as tg:
            tg.create_task(slow())
            tg.create_task(bad())
    except ExceptionGroup as eg:
        print("caught", str(eg))
    return 0


asyncio.run(main())
