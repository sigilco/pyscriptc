"""The adversarial fuel/depth/budget pins of the compile-time executor (#1774).

Every shape here is a compile-time bomb if the executor's budgets slip:
the answer must be MISSING, fast - never a wrong compile-time value,
never a hang, never an allocation the host cannot afford. These are
regression pins over protections the executor already carries; a future
executor change that drops one turns the pin red instead of the compile.
"""

from __future__ import annotations

import time

from pyscriptc.ctfe import MISSING, execute_function
from pyscriptc.lower import lower_source


def _load(src: str) -> dict:
    out = lower_source(src, "probe.py")
    return {f["name"]: ([p["name"] for p in f["params"]], f["body"]) for f in out["functions"]}


def _refuses_fast(src: str, budget: float = 10.0) -> float:
    fns = _load(src)
    start = time.monotonic()
    result = execute_function("f", [], fns)
    elapsed = time.monotonic() - start
    assert result is MISSING
    assert elapsed < budget, f"the refusal took {elapsed:.1f}s"
    return elapsed


def test_list_repetition_bomb_refuses() -> None:
    # `[0] * 10**8` is one step allocating hundreds of megabytes: the
    # executor must refuse the repetition, not materialize it.
    _refuses_fast(
        """
def f() -> int:
    xs: list[int] = [0] * 100000000
    return len(xs)
"""
    )


def test_string_repetition_bomb_refuses() -> None:
    _refuses_fast(
        """
def f() -> int:
    s: str = "abcdef" * 10000000
    return len(s)
"""
    )


def test_bigint_power_bomb_refuses() -> None:
    # `2 ** 1000000` is a megabit bigint: small steps, giant arithmetic.
    _refuses_fast(
        """
def f() -> int:
    x = 2 ** 1000000
    return x % 10
"""
    )


def test_exponential_recursion_refuses_on_fuel() -> None:
    # g(n) = 2*g(n-1): the depth cap does not save this one - the call
    # count doubles per level, so only the fuel budget catches it.
    _refuses_fast(
        """
def g(n: int) -> int:
    if n == 0:
        return 0
    return g(n - 1) + g(n - 1)

def f() -> int:
    return g(100)
"""
    )


def test_quadratic_string_concat_loop_refuses() -> None:
    # 100k iterations of concatenation is quadratic work per step count:
    # the fuel budget must fire long before the allocation does.
    _refuses_fast(
        """
def f() -> int:
    s: str = ""
    for i in range(100000):
        s = s + "aaaaaaaaaa"
    return len(s)
"""
    )


def test_nested_loop_fuel_multiplication_refuses() -> None:
    _refuses_fast(
        """
def f() -> int:
    total = 0
    for i in range(10000):
        for j in range(10000):
            total += 1
    return total
"""
    )


def test_mutual_recursion_past_the_cap_refuses() -> None:
    fns = _load(
        """
def even(n: int) -> bool:
    if n == 0:
        return True
    return odd(n - 1)

def odd(n: int) -> bool:
    if n == 0:
        return False
    return even(n - 1)

def f() -> int:
    return 1 if even(100000) else 0
"""
    )
    assert execute_function("f", [], fns) is MISSING


def test_honest_computation_inside_budget_still_answers() -> None:
    # The control: the budgets must not refuse the shapes the executor is
    # for. If this pin goes red the budgets are calibrated too tight, and
    # the fold silently stops firing - the worse failure mode.
    fns = _load(
        """
def build() -> list[int]:
    out: list[int] = []
    for i in range(50):
        out.append(i * 2)
    return out

def f() -> int:
    total = 0
    for v in build():
        total += v
    return total
"""
    )
    assert execute_function("f", [], fns) == sum(i * 2 for i in range(50))
