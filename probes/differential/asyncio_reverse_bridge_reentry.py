# SPDX-License-Identifier: Apache-2.0
"""Loop handles are per-run: stale handles close and a later run gets a fresh loop."""

import asyncio
import threading


def callback(value: int) -> None:
    print("callback", value)


def inject(loop: asyncio.AbstractEventLoop, value: int) -> None:
    loop.call_soon_threadsafe(callback, value)


def closed_worker(loop: asyncio.AbstractEventLoop) -> None:
    try:
        loop.call_soon_threadsafe(callback, 99)
    except RuntimeError:
        print("callback closed")
    if loop.is_closed():
        print("coroutine closed")
    else:
        asyncio.run_coroutine_threadsafe(noop(), loop)


async def noop() -> None:
    return None


async def round_once(value: int) -> asyncio.AbstractEventLoop:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    worker_thread: threading.Thread = threading.Thread(target=inject, args=(loop, value))
    worker_thread.start()
    await asyncio.sleep(0.1)
    worker_thread.join()
    return loop


first_loop: asyncio.AbstractEventLoop = asyncio.run(round_once(1))
print("first done")
stale_thread: threading.Thread = threading.Thread(target=closed_worker, args=(first_loop,))
stale_thread.start()
stale_thread.join()
asyncio.run(round_once(2))
print("second done")
