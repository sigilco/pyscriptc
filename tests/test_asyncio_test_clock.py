# SPDX-License-Identifier: Apache-2.0
"""The opt-in deterministic asyncio test clock.

PYSC_ASYNC_VIRTUAL_CLOCK is test infrastructure, not a semantic switch: it
keeps the same task order while removing real-time sleeps from timer-only
loops. Reverse-bridge rows join the same deterministic schedule in virtual
mode; other external completion sources refuse explicitly rather than mixing
real and virtual time.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

TIMERS = """\
import asyncio


async def delayed(n: int, delay: float) -> None:
    await asyncio.sleep(delay)
    print("done", n)


async def main() -> int:
    first: asyncio.Task[None] = asyncio.create_task(delayed(1, 0.60))
    second: asyncio.Task[None] = asyncio.create_task(delayed(2, 0.10))
    await first
    await second
    return 0


print(asyncio.run(main()))
"""

THREAD = """\
import asyncio


def work() -> int:
    return 1


async def main() -> int:
    print(await asyncio.to_thread(work))
    return 0


print(asyncio.run(main()))
"""


def _compile_path(tmp_path: Path, name: str, path: Path) -> Path:
    out = tmp_path / name
    built = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--skip-check", "--emit", "bin", "-o", str(out)],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    assert out.is_file()
    return out


def _compile(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    return _compile_path(tmp_path, name, path)


def test_virtual_clock_skips_real_timer_idle_time(tmp_path: Path) -> None:
    binary = _compile(tmp_path, "timer_order", TIMERS)
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    started = time.monotonic()
    done = subprocess.run([str(binary)], capture_output=True, text=True, env=env)
    elapsed = time.monotonic() - started
    assert done.returncode == 0, done.stderr
    assert done.stdout == "done 2\ndone 1\n0\n"
    assert elapsed < 0.45


def test_virtual_clock_models_reverse_bridge_input(tmp_path: Path) -> None:
    probe = ROOT / "probes" / "differential" / "asyncio_reverse_bridge_virtual.py"
    binary = _compile_path(tmp_path, "reverse_bridge_virtual", probe)
    expected = subprocess.run([sys.executable, str(probe)], capture_output=True, text=True)
    assert expected.returncode == 0, expected.stderr
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    started = time.monotonic()
    first = subprocess.run([str(binary)], capture_output=True, text=True, env=env)
    elapsed = time.monotonic() - started
    assert first.returncode == 0, first.stderr
    assert (first.stdout, first.stderr) == (expected.stdout, expected.stderr)
    assert elapsed < 0.25
    for _ in range(2):
        repeated = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=2)
        assert (repeated.stdout, repeated.stderr, repeated.returncode) == (first.stdout, first.stderr, first.returncode)


def test_virtual_clock_refuses_external_thread_completion(tmp_path: Path) -> None:
    binary = _compile(tmp_path, "thread_clock", THREAD)
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    done = subprocess.run([str(binary)], capture_output=True, text=True, env=env)
    assert done.returncode != 0
    assert "deterministic asyncio test clock" in done.stderr
