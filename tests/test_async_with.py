"""`async with` over user classes: the control flow mirrors `_with_cm` with
the dunder calls awaited - enter binds the target, exit runs on the normal
and the raised path, and a truthy `__aexit__` suppresses. Suspension inside
the enter, the body, the clean exit and the raised exit all byte-match the
oracle.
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

HEADER = """\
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

"""

BASIC = (
    HEADER
    + """

async def main() -> int:
    async with Res(1) as x:
        print("body", x)
    print("after")
    return 0


print(asyncio.run(main()))
"""
)

NOTARGET = (
    HEADER
    + """

async def main() -> int:
    async with Res(2):
        print("body")
    return 0


print(asyncio.run(main()))
"""
)

NESTED = (
    HEADER
    + """

async def main() -> int:
    async with Res(1) as a:
        async with Res(2) as b:
            print("inner", a, b)
    return 0


print(asyncio.run(main()))
"""
)

PROPAGATE = (
    HEADER
    + """

async def main() -> int:
    try:
        async with Res(1):
            raise KeyError("k")
    except KeyError:
        print("propagated")
    return 0


print(asyncio.run(main()))
"""
)

SUPPRESS = """\
import asyncio


class Swallower:
    async def __aenter__(self) -> int:
        return 1

    async def __aexit__(self, t: str | None, v: Exception | None, tb: str | None) -> bool:
        print("exit sees exc:", t is not None)
        return True


async def main() -> int:
    async with Swallower():
        raise ValueError("boom")
    print("survived")
    return 0


print(asyncio.run(main()))
"""

SUSPEND = """\
import asyncio


class Res:
    async def __aenter__(self) -> int:
        await asyncio.sleep(0)
        print("enter after sleep")
        return 1

    async def __aexit__(self, t: str | None, v: Exception | None, tb: str | None) -> bool:
        await asyncio.sleep(0)
        print("exit after sleep")
        return False


async def main() -> int:
    async with Res():
        await asyncio.sleep(0)
        print("body after sleep")
    print("done")
    return 0


print(asyncio.run(main()))
"""

RAISED_SUSPEND = """\
import asyncio


class Res:
    async def __aenter__(self) -> int:
        return 1

    async def __aexit__(self, t: str | None, v: Exception | None, tb: str | None) -> bool:
        await asyncio.sleep(0)
        print("exit suspended, suppressing")
        return True


async def main() -> int:
    async with Res():
        await asyncio.sleep(0)
        raise ValueError("mid-suspension")
    print("survived")
    return 0


print(asyncio.run(main()))
"""

LOOP = (
    HEADER
    + """

async def main() -> int:
    for i in range(3):
        async with Res(i):
            if i == 0:
                continue
            if i == 2:
                break
            print("iter", i)
    print("after loop")
    return 0


print(asyncio.run(main()))
"""
)

MULTI = (
    HEADER
    + """

async def main() -> int:
    async with Res(1) as a, Res(2) as b:
        print("both", a, b)
    return 0


print(asyncio.run(main()))
"""
)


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


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("basic", BASIC),
        ("notarget", NOTARGET),
        ("nested", NESTED),
        ("propagate", PROPAGATE),
        ("suppress", SUPPRESS),
        ("suspend", SUSPEND),
        ("raised_suspend", RAISED_SUSPEND),
        ("loop", LOOP),
        ("multi", MULTI),
    ],
)
def test_async_with_matches_cpython(tmp_path: Path, name: str, source: str) -> None:
    got, expected = _run_both(tmp_path, name, source)
    assert expected
    assert got == expected


def test_async_with_typeshed_spelling(tmp_path: Path) -> None:
    """The typeshed `__aexit__` annotations erase onto the carrier slots
    (issue #1803): `type[BaseException] | None` fills the class-name slot
    and `BaseException | None` the exception slot, mixed freely with the
    legacy `str | None` traceback spelling.
    """
    source = """\
import asyncio


class Res:
    async def __aenter__(self) -> int:
        print("enter")
        return 1

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        tb: str | None,
    ) -> bool:
        print("exit", exc_value)
        return False


async def main() -> int:
    async with Res() as x:
        print("body", x)
    try:
        async with Res():
            raise ValueError("boom")
    except ValueError:
        print("propagated")
    return 0


print(asyncio.run(main()))
"""
    got, expected = _run_both(tmp_path, "aw_typeshed", source)
    assert expected
    assert got == expected


def test_async_with_lock_composes(tmp_path: Path) -> None:
    source = """\
import asyncio


async def main() -> int:
    lock: asyncio.Lock = asyncio.Lock()
    async with lock:
        print("held")
    return 0


print(asyncio.run(main()))
"""
    got, expected = _run_both(tmp_path, "aw_lock", source)
    assert expected
    assert got == expected


def test_async_with_lock_release_paths(tmp_path: Path) -> None:
    source = """\
import asyncio


async def worker(lock: asyncio.Lock, tag: int) -> int:
    async with lock:
        print("held", tag)
        await asyncio.sleep(0)
    print("out", tag)
    return 0


async def sem() -> int:
    s = asyncio.Semaphore(1)
    async with s:
        print("sem")
    return 0


async def excpath() -> int:
    lock = asyncio.Lock()
    try:
        async with lock:
            raise ValueError()
    except ValueError:
        print("caught")
    print("free", lock.locked())
    return 0


async def main() -> int:
    lock = asyncio.Lock()
    await worker(lock, 1)
    t = asyncio.create_task(worker(lock, 2))
    async with lock as x:
        print("as", x is None)
    await t
    await sem()
    await excpath()
    return 0


print(asyncio.run(main()))
"""
    got, expected = _run_both(tmp_path, "aw_lock_paths", source)
    assert expected
    assert got == expected
