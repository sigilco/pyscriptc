# SPDX-License-Identifier: Apache-2.0
"""The reverse cross-thread asyncio bridge.

A worker thread can inject a fully bound callback with
`loop.call_soon_threadsafe` or submit a coroutine with
`asyncio.run_coroutine_threadsafe`. The loop thread remains the only thread
that creates or drives tasks; the future copies the narrowed scalar result
under its own lock.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.emit.llvm._driver import refuse_unsupported_target
from pyscriptc.errors import IRError
from pyscriptc.llvm import emit_llvm
from pyscriptc.lower import lower_file, lower_source

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
PROBE = ROOT / "probes" / "differential" / "asyncio_reverse_bridge.py"
REENTRY_PROBE = ROOT / "probes" / "differential" / "asyncio_reverse_bridge_reentry.py"


def _compile(path: Path, out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(out), *extra],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )


def test_reverse_bridge_probe_matches_cpython(tmp_path: Path) -> None:
    expected = subprocess.run([sys.executable, str(PROBE)], capture_output=True, text=True)
    built = _compile(PROBE, tmp_path / "reverse_bridge")
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(tmp_path / "reverse_bridge")], capture_output=True, text=True, timeout=5)
    assert ran.stdout == expected.stdout
    assert ran.stderr == expected.stderr
    assert ran.returncode == expected.returncode


def test_reverse_bridge_reentry_probe_matches_cpython(tmp_path: Path) -> None:
    expected = subprocess.run([sys.executable, str(REENTRY_PROBE)], capture_output=True, text=True)
    built = _compile(REENTRY_PROBE, tmp_path / "reverse_bridge_reentry")
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(tmp_path / "reverse_bridge_reentry")], capture_output=True, text=True, timeout=5)
    assert ran.stdout == expected.stdout
    assert ran.stderr == expected.stderr
    assert ran.returncode == expected.returncode


def test_reverse_bridge_from_import_future_spelling(tmp_path: Path) -> None:
    source = """\
import asyncio
import threading
from concurrent.futures import CancelledError, Future


async def slow() -> int:
    await asyncio.sleep(1.0)
    return 2


def worker(loop: asyncio.AbstractEventLoop) -> None:
    fut: Future[int] = asyncio.run_coroutine_threadsafe(slow(), loop)
    fut.cancel()
    print("cancelled now", fut.cancelled())
    try:
        fut.result()
    except CancelledError:
        print("cancelled")


async def main() -> int:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    t: threading.Thread = threading.Thread(target=worker, args=(loop,))
    t.start()
    await asyncio.sleep(0.2)
    t.join()
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "bridge_from.py"
    path.write_text(source, encoding="utf-8")
    expected = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True)
    built = _compile(path, tmp_path / "bridge_from")
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(tmp_path / "bridge_from")], capture_output=True, text=True, timeout=5)
    assert (ran.stdout, ran.stderr, ran.returncode) == (expected.stdout, expected.stderr, expected.returncode)


def test_call_soon_threadsafe_rejects_value_returning_callback() -> None:
    module = lower_source(
        """\
import asyncio


def callback() -> int:
    return 1


def worker(loop: asyncio.AbstractEventLoop) -> None:
    loop.call_soon_threadsafe(callback)
""",
        filename="bad_callback.py",
    )
    assert any(f["code"] == "PS2002" and "return None" in f["message"] for f in module["fences"])


def test_call_soon_threadsafe_rejects_mutable_argument() -> None:
    module = lower_source(
        """\
import asyncio


def callback(values: list[int]) -> None:
    print(len(values))


def worker(loop: asyncio.AbstractEventLoop) -> None:
    loop.call_soon_threadsafe(callback, [1])
""",
        filename="bad_callback_arg.py",
    )
    assert any(f["code"] == "PS2002" and "arguments are narrowed" in f["message"] for f in module["fences"])


def test_run_coroutine_threadsafe_rejects_container_result() -> None:
    module = lower_source(
        """\
import asyncio


async def values() -> list[int]:
    return [1]


def worker(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.run_coroutine_threadsafe(values(), loop)
""",
        filename="bad_result.py",
    )
    assert any(f["code"] == "PS2002" and "narrowed" in f["message"] for f in module["fences"])


def test_future_exception_returns_an_optional_exception(tmp_path: Path) -> None:
    source = """\
import asyncio
import concurrent.futures
import threading


async def bad() -> int:
    raise ValueError("broken")


async def good() -> int:
    return 3


def worker(loop: asyncio.AbstractEventLoop) -> None:
    fbad: concurrent.futures.Future[int] = asyncio.run_coroutine_threadsafe(coro=bad(), loop=loop)
    bad_exc = fbad.exception(timeout=None)
    print("bad", bad_exc is not None)
    fgood: concurrent.futures.Future[int] = asyncio.run_coroutine_threadsafe(good(), loop)
    good_exc = fgood.exception(timeout=1.0)
    print("good", good_exc is not None)


async def main() -> int:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()
    t: threading.Thread = threading.Thread(target=worker, args=(loop,))
    t.start()
    await asyncio.sleep(0.1)
    t.join()
    return 0


print(asyncio.run(main()))
"""
    path = tmp_path / "future_exception.py"
    path.write_text(source, encoding="utf-8")
    expected = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True)
    built = _compile(path, tmp_path / "future_exception")
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(tmp_path / "future_exception")], capture_output=True, text=True, timeout=5)
    assert (ran.stdout, ran.stderr, ran.returncode) == (expected.stdout, expected.stderr, expected.returncode)


def test_wasm_target_refuses_the_reverse_bridge(tmp_path: Path) -> None:
    module, _ = lower_file(str(PROBE))
    text = emit_llvm(module, standalone=True, wasm=True)
    with pytest.raises(IRError, match="no working pthreads"):
        refuse_unsupported_target(text, "wasm32-wasi-musl")
    assert "ps_loop_submit_coroutine" in text
