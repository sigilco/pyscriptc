# SPDX-License-Identifier: Apache-2.0
"""Issue #1871: `global` after use is a CPython SyntaxError, not a compile.

CPython refuses `global x` when the name was assigned or used earlier in
the same scope. The native pipeline resolved the name statically instead,
silently compiling a program CPython rejects - the divergence the
zero-friction rule forbids. The refusal carries CPython's own wording.
"""

from __future__ import annotations

from pyscriptc.lower import Fence, lower_source


def _fence_or_none(src: str) -> Fence | None:
    try:
        lower_source(src, "case.py")
    except Fence as fence:
        return fence
    return None


def test_assign_before_global_fences():
    src = "def f() -> int:\n    x = 1\n    global x\n    return x\n"
    fence = _fence_or_none(src)
    assert fence is not None and fence.code == "PS2002"
    assert "assigned to before global declaration" in fence.message
    assert "SyntaxError" in fence.message


def test_use_before_global_fences():
    src = "total: int = 5\ndef f() -> int:\n    y = total\n    global total\n    return y\n"
    fence = _fence_or_none(src)
    assert fence is not None and "used prior to global declaration" in fence.message


def test_use_in_nested_block_fences():
    src = "total: int = 5\ndef f() -> int:\n    if True:\n        total\n    global total\n    return 1\n"
    fence = _fence_or_none(src)
    assert fence is not None and "used prior to global declaration" in fence.message


def test_global_before_use_compiles():
    src = "count: int = 0\ndef bump() -> None:\n    global count\n    count = count + 1\nbump()\nprint(count)\n"
    assert _fence_or_none(src) is None


def test_no_global_compiles():
    src = "def f() -> int:\n    x = 1\n    return x\n"
    assert _fence_or_none(src) is None


def test_nested_function_use_does_not_count():
    # The nested body is its own scope under CPython's symtable: only the
    # enclosing function's own uses precede the declaration.
    src = (
        "total: int = 5\ndef f() -> int:\n    def g() -> int:\n        return total\n    global total\n    return g()\n"
    )
    assert _fence_or_none(src) is None


def test_comprehension_target_does_not_count():
    # The comprehension target is comprehension-scoped in python 3, so it
    # is neither a store nor a use in the enclosing scope.
    src = "x: int = 1\ndef f() -> None:\n    ys = [x for x in [1]]\n    global x\n    print(len(ys))\n"
    assert _fence_or_none(src) is None


def test_async_function_fences():
    src = "async def f() -> int:\n    x = 1\n    global x\n    return x\n"
    fence = _fence_or_none(src)
    assert fence is not None and "assigned to before global declaration" in fence.message
