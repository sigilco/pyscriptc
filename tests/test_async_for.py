"""`async for` over user classes with the async iterator protocol: the
desugar binds `it.__aiter__()` once and drains `await it.__anext__()` until
StopAsyncIteration, with break/continue/else, suspension inside the body,
nesting and re-iteration over a separate iterator class all byte-matching
the oracle. The protocol-shape fences stop the compile with the reason.

Note: a program with two coroutines draining distinct iterator types where
the first suspends on asyncio.sleep inside the drain hits the pre-existing
coroutine frame corruption of issue #1737 - a master-level miscompile the
manual spelling shares, not an async-for composition defect.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
ENV.pop("PYSC_CORO", None)


def _run_both(tmp_path: Path, name: str, source: str) -> tuple[str, str]:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    expected = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True).stdout
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / name),
            "--run",
        ],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    return built.stdout, expected


_COUNTER = """
import asyncio


class Counter:
    n: int

    def __init__(self, n: int) -> None:
        self.n = n

    def __aiter__(self) -> "Counter":
        return self

    async def __anext__(self) -> int:
        if self.n <= 0:
            raise StopAsyncIteration()
        self.n = self.n - 1
        return self.n

"""


def _wrap(body: str) -> str:
    return _COUNTER + "\nasync def main() -> int:\n" + body + "\n    return 0\n\n\nprint(asyncio.run(main()))\n"


BASIC = _wrap("    total: int = 0\n    async for v in Counter(3):\n        total = total + v\n    print(total)\n")

BREAK = _wrap(
    "    total: int = 0\n"
    "    async for v in Counter(5):\n"
    "        if v == 2:\n"
    "            break\n"
    "        total = total + v\n"
    "    print(total)\n"
)

CONTINUE = _wrap(
    "    total: int = 0\n"
    "    async for v in Counter(4):\n"
    "        if v == 2:\n"
    "            continue\n"
    "        total = total + v\n"
    "    print(total)\n"
)

ELSE = _wrap("    async for v in Counter(2):\n        print(v)\n    else:\n        print('else')\n")

ELSE_BREAK = _wrap(
    "    async for v in Counter(3):\n"
    "        if v == 1:\n"
    "            break\n"
    "    else:\n"
    "        print('else')\n"
    "    print('done')\n"
)

SUSPEND = _wrap(
    "    total: int = 0\n"
    "    async for v in Counter(2):\n"
    "        await asyncio.sleep(0)\n"
    "        total = total + v\n"
    "    print(total)\n"
)

NESTED = _wrap(
    "    total: int = 0\n"
    "    async for a in Counter(2):\n"
    "        async for b in Counter(2):\n"
    "            total = total + a * 10 + b\n"
    "    print(total)\n"
)

SEPARATE = """
import asyncio


class Iter:
    src: "Range2"
    i: int

    def __init__(self, src: "Range2") -> None:
        self.src = src
        self.i = 0

    def __aiter__(self) -> "Iter":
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
    r: Range2 = Range2(2)
    async for v in r:
        total = total + v
    async for v in r:
        total = total + v
    print(total)
    return 0


print(asyncio.run(main()))
"""


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("basic", BASIC),
        ("break", BREAK),
        ("continue", CONTINUE),
        ("else", ELSE),
        ("else_break", ELSE_BREAK),
        ("suspend", SUSPEND),
        ("nested", NESTED),
        ("separate", SEPARATE),
    ],
)
def test_async_for_byte_match(tmp_path: Path, name: str, source: str) -> None:
    native, oracle = _run_both(tmp_path, f"af_{name}", source)
    assert native == oracle


def _compile(tmp_path: Path, name: str, source: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / name),
        ],
        capture_output=True,
        text=True,
        env=ENV,
    )


def test_async_for_missing_aiter_fences(tmp_path: Path) -> None:
    built = _compile(
        tmp_path,
        "af_noaiter",
        "import asyncio\n\n\n"
        "class Plain:\n"
        "    async def __anext__(self) -> int:\n"
        "        raise StopAsyncIteration()\n\n\n"
        "async def main() -> int:\n"
        "    async for v in Plain():\n"
        "        print(v)\n"
        "    return 0\n\n\n"
        "print(asyncio.run(main()))\n",
    )
    assert built.returncode != 0
    assert "needs an __aiter__ method" in built.stderr


def test_async_for_sync_anext_fences(tmp_path: Path) -> None:
    built = _compile(
        tmp_path,
        "af_syncanext",
        "import asyncio\n\n\n"
        "class Sync:\n"
        '    def __aiter__(self) -> "Sync":\n'
        "        return self\n\n"
        "    def __anext__(self) -> int:\n"
        "        raise StopAsyncIteration()\n\n\n"
        "async def main() -> int:\n"
        "    async for v in Sync():\n"
        "        print(v)\n"
        "    return 0\n\n\n"
        "print(asyncio.run(main()))\n",
    )
    assert built.returncode != 0
    assert "__anext__ is async def" in built.stderr
