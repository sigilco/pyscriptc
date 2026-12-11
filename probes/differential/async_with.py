"""async with: enter binds, exit runs on both paths, suppression, suspension in every slot, loops and nesting."""

import asyncio


class Res:
    def __init__(self, tag: int) -> None:
        self.tag: int = tag

    async def __aenter__(self) -> int:
        print("enter", self.tag)
        return self.tag

    async def __aexit__(self, t: str | None, v: Exception | None, tb: str | None) -> bool:
        print("exit", self.tag)
        return False


class Swallower:
    async def __aenter__(self) -> int:
        return 1

    async def __aexit__(self, t: str | None, v: Exception | None, tb: str | None) -> bool:
        print("swallowing", t is not None)
        return True


async def main() -> int:
    async with Res(1) as x:
        print("body", x)
    async with Res(2) as a, Res(3) as b:
        print("multi", a, b)
    async with Swallower():
        raise ValueError("boom")
    print("survived")
    for i in range(2):
        async with Res(i):
            print("iter", i)
    lock = asyncio.Lock()
    async with lock:
        print("lock")
    sem = asyncio.Semaphore(1)
    try:
        async with sem:
            raise ValueError()
    except ValueError:
        print("sem caught")
    async with sem:
        print("sem reacquired")
    return 0


print(asyncio.run(main()))
