from __future__ import annotations

import asyncio


class Counter:
    n: int

    def __init__(self, n: int) -> None:
        self.n = n

    def __aiter__(self) -> Counter:
        return self

    async def __anext__(self) -> int:
        if self.n <= 0:
            raise StopAsyncIteration()
        self.n = self.n - 1
        return self.n


class Iter:
    src: Range2
    i: int

    def __init__(self, src: Range2) -> None:
        self.src = src
        self.i = 0

    def __aiter__(self) -> Iter:
        return self

    async def __anext__(self) -> int:
        if self.i >= self.src.n:
            raise StopAsyncIteration()
        self.i = self.i + 1
        return self.i


class Range2:
    n: int

    def __init__(self, n: int) -> None:
        self.n = n

    def __aiter__(self) -> Iter:
        return Iter(self)


async def main() -> int:
    total: int = 0
    async for v in Counter(3):
        total = total + v
    print(total)
    async for v in Counter(4):
        if v == 2:
            break
        total = total + v
    print(total)
    total = 0
    async for v in Counter(4):
        if v == 2:
            continue
        total = total + v
    print(total)
    async for v in Counter(2):
        print(v)
    else:
        print("else")
    total = 0
    async for v in Counter(2):
        await asyncio.sleep(0)
        total = total + v
    print(total)
    total = 0
    async for a in Counter(2):
        async for b in Counter(2):
            total = total + a * 10 + b
    print(total)
    total = 0
    r: Range2 = Range2(2)
    async for v in r:
        total = total + v
    async for v in r:
        total = total + v
    print(total)
    return 0


print(asyncio.run(main()))
