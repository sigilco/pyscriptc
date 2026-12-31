# SPDX-License-Identifier: Apache-2.0
"""Reverse-bridge events ordered for the deterministic asyncio test clock."""

import asyncio
import concurrent.futures
import threading

first_seen: threading.Event = threading.Event()
third_seen: threading.Event = threading.Event()
worker_done: threading.Event = threading.Event()


def callback_first() -> None:
    print("callback first")
    first_seen.set()


def callback_third() -> None:
    print("callback third")
    third_seen.set()


async def delayed() -> str:
    await asyncio.sleep(0.4)
    print("task second")
    return "second"


def worker(loop: asyncio.AbstractEventLoop) -> None:
    loop.call_soon_threadsafe(callback_first)
    first_seen.wait()
    fut: concurrent.futures.Future[str] = asyncio.run_coroutine_threadsafe(delayed(), loop)
    print("future", fut.result())
    loop.call_soon_threadsafe(callback_third)
    third_seen.wait()
    worker_done.set()


async def main() -> int:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    thread: threading.Thread = threading.Thread(target=worker, args=(loop,))
    thread.start()
    while not worker_done.is_set():
        await asyncio.sleep(0.01)
    thread.join()
    print("root done")
    return 0


print(asyncio.run(main()))
