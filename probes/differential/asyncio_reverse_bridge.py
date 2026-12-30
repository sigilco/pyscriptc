# SPDX-License-Identifier: Apache-2.0
"""The reverse asyncio bridge: worker threads inject callbacks and coroutines."""

import asyncio
import concurrent.futures
import threading


def callback(value: int) -> None:
    print("callback", value)


def callback_mixed(value: int, ratio: float, flag: bool, text: str, data: bytes) -> None:
    print("mixed", value, ratio, flag, text, data)


async def text() -> str:
    await asyncio.sleep(0.02)
    return "hello"


async def bad() -> int:
    await asyncio.sleep(0.02)
    raise ValueError("broken")


async def slow() -> int:
    await asyncio.sleep(0.2)
    return 3


async def payload() -> bytes:
    return b"data"


async def nothing() -> None:
    return None


def worker(loop: asyncio.AbstractEventLoop) -> None:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        print("worker no loop")
    loop.call_soon_threadsafe(callback, 42)
    text_value: str = "a"
    text_value += "bc"
    data_value: bytes = b"x"
    data_value += b"y"
    loop.call_soon_threadsafe(callback_mixed, 7, 2.5, True, text_value, data_value)
    prefix: str = "captured"

    def closure_callback(value: str) -> None:
        print(prefix, value)

    state_value: str = "st"
    state_value += "ate"
    loop.call_soon_threadsafe(closure_callback, state_value)
    ftext: concurrent.futures.Future[str] = asyncio.run_coroutine_threadsafe(text(), loop)
    print("text", ftext.result())
    fbad: concurrent.futures.Future[int] = asyncio.run_coroutine_threadsafe(bad(), loop)
    try:
        fbad.result()
    except ValueError:
        print("value error")
    bad_exc = fbad.exception()
    print("exception flag", bad_exc is not None)
    try:
        fbad.result()
    except ValueError:
        print("value error again")
    bad_exc2 = fbad.exception()
    print("exception flag again", bad_exc2 is not None)
    ftime: concurrent.futures.Future[int] = asyncio.run_coroutine_threadsafe(slow(), loop)
    print("early", ftime.done())
    try:
        ftime.result(-1)
    except concurrent.futures.TimeoutError:
        print("negative timeout")
    try:
        ftime.result(-0.1)
    except concurrent.futures.TimeoutError:
        print("fractional negative timeout")
    try:
        ftime.result(0.01)
    except concurrent.futures.TimeoutError:
        print("timeout")
    print("late", ftime.result(None))
    fcancel: concurrent.futures.Future[int] = asyncio.run_coroutine_threadsafe(slow(), loop)
    print("cancel", fcancel.cancel())
    print("cancelled immediate", fcancel.cancelled())
    try:
        fcancel.result(0.5)
    except concurrent.futures.CancelledError:
        print("cancelled")
    print("cancelled flag", fcancel.cancelled())
    try:
        fcancel.exception()
    except concurrent.futures.CancelledError:
        print("exception cancelled")
    fbytes: concurrent.futures.Future[bytes] = asyncio.run_coroutine_threadsafe(payload(), loop)
    print("bytes", fbytes.result())
    fnone: concurrent.futures.Future[None] = asyncio.run_coroutine_threadsafe(nothing(), loop)
    fnone.result()
    print("none done", fnone.done())


async def main() -> int:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    worker_thread: threading.Thread = threading.Thread(target=worker, args=(loop,))
    worker_thread.start()
    await asyncio.sleep(0.5)
    worker_thread.join()
    print("root done")
    return 0


try:
    asyncio.get_running_loop()
except RuntimeError:
    print("no loop outside")
print(asyncio.run(main()))
