# SPDX-License-Identifier: Apache-2.0
# asyncio.open_connection to a closed port raises ConnectionRefusedError
# with the peer pair in the message (#177): the connect is non-blocking
# under the hood, the refusal surfaces at the completion with the errno
# class CPython raises. Port 1 on loopback is never listening.
import asyncio


async def run() -> None:
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", 1)
        print("connected unexpectedly")
    except ConnectionRefusedError as e:
        print("refused:", e)


asyncio.run(run())
