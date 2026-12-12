import functools

fib_calls: list[int] = []


@functools.cache
def fib(n: int) -> int:
    fib_calls.append(n)
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)


@functools.cache
def make_answer() -> int:
    print("computing answer")
    return 42


@functools.lru_cache(maxsize=2)
def square(n: int) -> int:
    print("squaring", n)
    return n * n


@functools.lru_cache
def bare_double(n: int) -> int:
    print("doubling", n)
    return n * 2


@functools.lru_cache(maxsize=None)
def unbounded_inc(s: str) -> str:
    print("incrementing", s)
    return s + "!"


def main() -> int:
    print(fib(10))
    print(len(fib_calls))
    print(make_answer())
    print(make_answer())
    print(square(1))
    print(square(2))
    print(square(1))
    print(square(3))
    print(square(2))
    print(square(1))
    print(bare_double(7))
    print(bare_double(7))
    print(unbounded_inc("a"))
    print(unbounded_inc("a"))
    print(unbounded_inc("b"))
    return 0


print(main())
