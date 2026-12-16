# SPDX-License-Identifier: Apache-2.0
"""Run one process in a clean environment, with a time box.

Both sides of a receipt (the pinned oracle and the compiled artifact) run
through here: same working directory path, same minimal environment, a
fresh `HOME` for every run. Nothing of the caller's Python environment is
inherited, so neither side can reach the host's site-packages through it.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


class ExecutionError(Exception):
    """A process did not complete: it could not start, or it ran out of time."""


@dataclass(frozen=True)
class Completed:
    """One finished process."""

    stdout: bytes
    stderr: bytes
    # Negative when a signal ended the process, as in `subprocess`.
    returncode: int
    elapsed_ms: float
    # The `ru_maxrss` of exactly this child, in the platform's own unit
    # (bytes on macOS, KiB on Linux). None where `wait4` does not exist.
    max_rss: int | None


class Sandbox:
    """The run directory and `HOME` every run of one scenario shares.

    The paths are the same for every run, so a program that prints its
    working directory prints the same bytes on both sides. The contents are
    recreated before each run, so no run sees what an earlier one left.
    """

    def __init__(self, base: Path, files: Sequence[Path] = (), env: Mapping[str, str] | None = None) -> None:
        self.run_dir = base / "run"
        self.home = base / "home"
        self.tmp = base / "tmp"
        self.files = tuple(files)
        self.extra_env = dict(env or {})

    def reset(self) -> None:
        for directory in (self.run_dir, self.home, self.tmp):
            shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True)
        for source in self.files:
            shutil.copyfile(source, self.run_dir / source.name)

    def env(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", os.defpath),
            "HOME": str(self.home),
            "TMPDIR": str(self.tmp),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            # A onefile artifact inflates itself into this cache, so every
            # run of one is a first run.
            "PYSC_ONEFILE_CACHE": str(self.home / "onefile"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "PYTHONHASHSEED": "0",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
        env.update(self.extra_env)
        env.update(extra or {})
        # DIAGNOSTIC PROBE for #1990 - not for merge: the sandbox env is
        # restricted by design, so the lane-level PYSC_SHA_PORTABLE never
        # reached the artifact under test and the first probe was
        # inconclusive. Thread the PYSC_ experiment knobs through.
        for key, value in os.environ.items():
            if key.startswith("PYSC_SHA"):
                env[key] = value
        return env


def run_process(
    command: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    stdin: bytes = b"",
    timeout: float,
) -> Completed:
    """Run `command` to completion and return its bytes, exit code and cost."""

    with tempfile.TemporaryFile() as in_file, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        in_file.write(stdin)
        in_file.seek(0)
        start = time.perf_counter()
        try:
            process = subprocess.Popen(
                list(command),
                cwd=cwd,
                env=dict(env),
                stdin=in_file,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
        except OSError as error:
            raise ExecutionError(f"the process could not start: {error.strerror or error}") from error
        expired = threading.Event()

        def expire() -> None:
            expired.set()
            _kill_group(process.pid)

        timer = threading.Timer(timeout, expire)
        timer.start()
        try:
            max_rss = _wait(process)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
        except BaseException:
            _kill_group(process.pid)
            raise
        finally:
            timer.cancel()
        # Nothing the process started outlives its run.
        _kill_group(process.pid)
        if expired.is_set():
            raise ExecutionError(f"the process timed out after {timeout:g}s")
        out.seek(0)
        err.seek(0)
        return Completed(out.read(), err.read(), process.returncode, elapsed_ms, max_rss)


def _wait(process: subprocess.Popen) -> int | None:
    """Reap the child and return its own `ru_maxrss` where the host has `wait4`."""

    if not hasattr(os, "wait4"):
        process.wait()
        return None
    _pid, status, usage = os.wait4(process.pid, 0)
    process.returncode = os.waitstatus_to_exitcode(status)
    return int(usage.ru_maxrss)


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)
