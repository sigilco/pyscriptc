"""async generators: yields across suspension, exhaustion, exceptions, interleaving."""

import asyncio
from typing import AsyncGenerator, AsyncIterator


async def gen(n: int, step: int) -> AsyncIterator[int]:
    for i in range(n):
        await asyncio.sleep(0)
        yield i * step


async def boom() -> AsyncIterator[int]:
    yield 1
    await asyncio.sleep(0)
    raise ValueError("boom")


async def drain(tag: int, n: int, step: int) -> int:
    total: int = 0
    g = gen(n, step)
    it = g.__aiter__()
    while True:
        try:
            v: int = await it.__anext__()
        except StopAsyncIteration:
            break
        total = total + v
    print("drain", tag, total)
    return total


async def drain_for(tag: int, n: int, step: int) -> int:
    total: int = 0
    async for v in gen(n, step):
        total = total + v
    print("for", tag, total)
    return total


class Source:
    n: int

    def __init__(self, n: int) -> None:
        self.n = n

    async def gen(self) -> AsyncIterator[int]:
        for i in range(self.n):
            await asyncio.sleep(0)
            yield i


async def drain_method(tag: int, n: int) -> int:
    total: int = 0
    async for v in Source(n).gen():
        total = total + v
    print("method", tag, total)
    return total


async def guarded_gen(n: int) -> AsyncIterator[int]:
    for i in range(n):
        try:
            yield i
        except KeyError:
            yield 40 + i


async def echo() -> AsyncGenerator[int, str | None]:
    total: int = 0
    while True:
        word: str | None = yield total
        if word is None:
            break
        total = total + len(word)


async def main() -> int:
    a: int = await drain(1, 3, 10)
    b: int = await drain(2, 2, 100)
    c: int = await drain_for(3, 3, 10)
    d: int = await drain_method(4, 4)
    print("totals", a + b + c + d)
    g = boom()
    it = g.__aiter__()
    x: int = await it.__anext__()
    print("got", x)
    try:
        y: int = await it.__anext__()
        print("got", y)
    except ValueError:
        print("caught")
    # a bare yield in a generator that never awaits completes inline
    inline = gen(0, 1)
    it2 = inline.__aiter__()
    try:
        z: int = await it2.__anext__()
        print("never", z)
    except StopAsyncIteration:
        print("empty")
    # athrow: unguarded propagates, guarded yields, fresh raises without the body
    g2 = gen(3, 1)
    it3 = g2.__aiter__()
    print("afirst", await it3.__anext__())
    try:
        await g2.athrow(ValueError)
        print("ano-raise")
    except ValueError:
        print("athrown")
    g3 = guarded_gen(2)
    it4 = g3.__aiter__()
    print("gfirst", await it4.__anext__())
    w: int = await g3.athrow(KeyError)
    print("guarded", w)
    # asend: the pump delivers values into the yield expression
    e = echo()
    print("efirst", await e.__anext__())
    print("eback", await e.asend("ab"))
    try:
        await e.asend(None)
        print("eno-stop")
    except StopAsyncIteration:
        print("estopped")
    # aclose: uncaught GeneratorExit swallows, catch-and-yield is a RuntimeError
    cl = gen(3, 1)
    await cl.__anext__()
    await cl.aclose()
    print("closed")
    yl = guarded_gen(2)
    await yl.__anext__()
    try:
        await yl.aclose()
        print("yno-error")
    except RuntimeError:
        print("yruntime")
    return 0


print(asyncio.run(main()))
