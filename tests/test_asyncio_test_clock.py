# SPDX-License-Identifier: Apache-2.0
"""The opt-in deterministic asyncio test clock.

PYSC_ASYNC_VIRTUAL_CLOCK is test infrastructure, not a semantic switch: it
keeps the same task order while removing real-time sleeps from timer-only
loops. External completion sources refuse explicitly rather than mixing real
and virtual time.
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


def _compile(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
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


def test_virtual_clock_skips_real_timer_idle_time(tmp_path: Path) -> None:
    binary = _compile(tmp_path, "timer_order", TIMERS)
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    started = time.monotonic()
    done = subprocess.run([str(binary)], capture_output=True, text=True, env=env)
    elapsed = time.monotonic() - started
    assert done.returncode == 0, done.stderr
    assert done.stdout == "done 2\ndone 1\n0\n"
    assert elapsed < 0.45


def test_virtual_clock_refuses_external_thread_completion(tmp_path: Path) -> None:
    binary = _compile(tmp_path, "thread_clock", THREAD)
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    done = subprocess.run([str(binary)], capture_output=True, text=True, env=env)
    assert done.returncode != 0
    assert "deterministic asyncio test clock" in done.stderr


def test_virtual_clock_orders_reverse_bridge_rows(tmp_path: Path) -> None:
    probe = ROOT / "probes" / "differential" / "asyncio_reverse_bridge_deterministic.py"
    binary = _compile(tmp_path, "reverse_bridge_clock", probe.read_text(encoding="utf-8"))
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    expected = "callback first\ntask second\nfuture second\ncallback third\nroot done\n0\n"
    started = time.monotonic()
    first = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=3)
    elapsed = time.monotonic() - started
    assert first.returncode == 0, first.stderr
    assert first.stdout == expected
    assert first.stderr == ""
    assert elapsed < 0.35
    for _ in range(5):
        ran = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=3)
        assert ran.returncode == 0, ran.stderr
        assert ran.stdout == expected
        assert ran.stderr == ""


def test_virtual_clock_waits_for_awake_reverse_bridge_producer(tmp_path: Path) -> None:
    probe = ROOT / "probes" / "differential" / "asyncio_reverse_bridge_virtual.py"
    binary = _compile(tmp_path, "reverse_bridge_virtual", probe.read_text(encoding="utf-8"))
    env = {**os.environ, "PYSC_ASYNC_VIRTUAL_CLOCK": "1"}
    expected = "callback 1\ncoroutine start\ncoroutine done\nresult 6\ncallback 2\ntimer\n0\n"
    started = time.monotonic()
    first = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=3)
    elapsed = time.monotonic() - started
    assert first.returncode == 0, first.stderr
    assert first.stdout == expected
    assert first.stderr == ""
    assert elapsed < 0.25
    for _ in range(3):
        ran = subprocess.run([str(binary)], capture_output=True, text=True, env=env, timeout=3)
        assert ran.returncode == 0, ran.stderr
        assert ran.stdout == expected
        assert ran.stderr == ""
