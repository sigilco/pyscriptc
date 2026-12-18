"""`inspect.isawaitable` folds statically on the value's type (issue #1819)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_isawaitable_coroutine_and_scalars_byte_exact(tmp_path: Path) -> None:
    source = (
        "import inspect\n"
        "\n"
        "async def af() -> int:\n"
        "    return 1\n"
        "\n"
        "def probe() -> int:\n"
        "    c = af()\n"
        "    print(inspect.isawaitable(c))\n"
        "    print(inspect.isawaitable(42))\n"
        "    print(inspect.isawaitable(\"s\"))\n"
        "    print(inspect.isawaitable([1]))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_isawaitable_conditional_await_byte_exact(tmp_path: Path) -> None:
    """The hermes watchdog shape: `await x` guarded on the fold."""
    source = (
        "from inspect import isawaitable\n"
        "import asyncio\n"
        "\n"
        "async def af() -> int:\n"
        "    return 7\n"
        "\n"
        "async def run() -> int:\n"
        "    c = af()\n"
        "    if isawaitable(c):\n"
        "        v: int = await c\n"
        "        print(v)\n"
        "    return 0\n"
        "\n"
        "def probe() -> int:\n"
        "    asyncio.run(run())\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_isawaitable_dynamic_fences(tmp_path: Path) -> None:
    """A value whose type the compiler cannot see cannot fold - the honest fence."""
    source = (
        "import inspect\n"
        "from typing import Any\n"
        "\n"
        "def probe(x: Any) -> int:\n"
        "    print(inspect.isawaitable(x))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "dynamic or union value is not lowered" in got.stderr
