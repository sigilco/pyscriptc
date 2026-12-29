# SPDX-License-Identifier: Apache-2.0
"""The checker server never outlives the compile (issue #1434).

Before the EOF shutdown fix, a `pyrefly tsp` server stayed alive after
the compile's last request: the LSP `exit` notification alone does not
stop the server, so the process sat until something killed it and every
inferred compile paid a timeout delay. The fix closes the server's
stdin, and the server exits on EOF.

The properties this file pins down:

- an adapter the test starts is gone after `close()` (the EOF shutdown,
  unit level, with a small tolerance window for the process to exit);
- a compile that ran the engine leaves no checker process behind (the
  end-to-end shape the issue asks to verify);
- a compile whose fences are not type fences starts no server at all
  (the infer gate), so there is nothing to leak either way.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from tests.test_gates import ENV, run_cli, write_case

needs_pyrefly = pytest.mark.skipif(shutil.which("pyrefly") is None, reason="pyrefly unavailable")

# How long a test waits for a closing server to actually exit before it
# calls the leak. The EOF exit is prompt; the window only absorbs the
# scheduler, so a leaked server (which never exits on its own) still
# fails the test.
EXIT_WINDOW_SECONDS = 5.0


TOKEN_ENV = "PYSC_CHECKER_SHUTDOWN_TOKEN"


def _pyrefly_pids(token: str | None = None) -> set[int]:
    """The pids of running `pyrefly` processes, optionally only this test's children."""

    out = subprocess.run(
        ["ps", "-eo", "pid=", "-o", "command="],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    pids: set[int] = set()
    wanted = f"{TOKEN_ENV}={token}".encode() if token is not None else None
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or "pyrefly" not in Path(parts[1]).name:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        if wanted is not None:
            try:
                environ = Path(f"/proc/{pid}/environ").read_bytes()
            except OSError:
                continue
            if wanted not in environ:
                continue
        pids.add(pid)
    return pids


def _checker_token(monkeypatch: pytest.MonkeyPatch) -> str:
    """Mark only this test's checker children in the parallel xdist process table."""

    token = f"pytest-{os.getpid()}-{time.monotonic_ns()}"
    monkeypatch.setenv(TOKEN_ENV, token)
    monkeypatch.setitem(ENV, TOKEN_ENV, token)
    return token


def _wait_gone(pids: set[int]) -> bool:
    """Poll until none of `pids` is alive, or give up after the window."""

    deadline = time.monotonic() + EXIT_WINDOW_SECONDS
    while time.monotonic() < deadline:
        alive = {pid for pid in pids if Path(f"/proc/{pid}").exists() or _pid_alive(pid)}
        if not alive:
            return True
        time.sleep(0.1)
    return not any(_pid_alive(pid) for pid in pids)


def _pid_alive(pid: int) -> bool:
    try:
        subprocess.run(["kill", "-0", str(pid)], check=True, capture_output=True)
    except subprocess.CalledProcessError:
        return False
    return True


@needs_pyrefly
def test_adapter_close_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """`close()` on the tsp adapter leaves no checker process behind."""

    from pyscriptc.typefacts import PyreflyTspFactsAdapter

    token = _checker_token(monkeypatch)
    adapter = PyreflyTspFactsAdapter()
    adapter._connect()
    started = _pyrefly_pids(token)
    assert started, "the adapter started no server to stop"
    adapter.close()
    assert _wait_gone(started), f"checker processes survived close(): {started}"


@needs_pyrefly
def test_an_inferred_compile_leaves_no_checker_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A compile that ran the engine exits clean, server and all."""

    token = _checker_token(monkeypatch)

    root = tmp_path / "tree"
    root.mkdir(parents=True)
    main_source = (
        "from helpers import add\n"
        "\n"
        "\n"
        "def main() -> None:\n"
        "    print(add(1, 2))\n"
        "\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    main()\n"
    )
    write_case(root, "__main__.py", main_source)
    write_case(root, "helpers.py", "def add(a, b):\n    return a + b\n")
    proc = run_cli("compile", str(root), "--program", "--emit", "ir", "--out-dir", str(tmp_path / "out"))
    assert proc.returncode == 0, proc.stderr
    assert _pyrefly_pids(token) == set(), f"checker processes survived the compile: {_pyrefly_pids(token)}"


def test_a_foreign_fence_compile_leaves_no_checker_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The infer gate keeps the engine out of a non-type fence compile.

    The gate test in `test_infer_gate.py` asserts the gate closed; this
    one additionally sweeps the process table, so a server started by
    any path fails here too.
    """

    from pyscriptc import factsbridge, typefacts

    token = _checker_token(monkeypatch)
    started: list[str] = []

    def _boom(self: object, *args: object, **kwargs: object) -> None:
        started.append(type(self).__name__)

    monkeypatch.setattr(typefacts.PyreflyTspFactsAdapter, "_connect", _boom)
    monkeypatch.setattr(factsbridge.PyreflyBridge, "open", _boom)
    root = tmp_path / "tree"
    root.mkdir(parents=True)
    write_case(root, "__main__.py", "import os\n\n\ndef f() -> None:\n    os.not_a_real_attr(1)\n")
    proc = run_cli(
        "compile",
        str(root),
        "--program",
        "--emit",
        "ir",
        "--out-dir",
        str(tmp_path / "out"),
        "--skip-check",
    )
    assert proc.returncode == 3, proc.stderr
    assert started == []
    assert _pyrefly_pids(token) == set()
