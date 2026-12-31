# SPDX-License-Identifier: Apache-2.0
"""Reverse-bridge rows stay ordered under the deterministic virtual clock."""

import asyncio
import concurrent.futures
import threading


def callback(value: int) -> None:
    print("callback", value)


async def delayed(value: int, delay: float) -> int:
    print("coroutine start")
    await asyncio.sleep(delay)
    print("coroutine done")
    return value * 2


def worker(loop: asyncio.AbstractEventLoop) -> None:
    loop.call_soon_threadsafe(callback, 1)
    future: concurrent.futures.Future[int] = asyncio.run_coroutine_threadsafe(delayed(3, 0.10), loop)
    print("result", future.result())
    loop.call_soon_threadsafe(callback, 2)


async def main() -> int:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    worker_thread: threading.Thread = threading.Thread(target=worker, args=(loop,))
    worker_thread.start()
    await asyncio.sleep(0.30)
    print("timer")
    worker_thread.join()
    return 0


print(asyncio.run(main()))
