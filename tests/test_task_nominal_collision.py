# SPDX-License-Identifier: Apache-2.0
"""A user class named `Task` does not collide with the asyncio handle
(issue #2505).

The method dispatch keyed the asyncio task methods on the class NAME
alone: any class spelled `Task` routed its `done`/`result`/`cancel`/
`cancelled` calls onto the asyncio symbols, and `_task_method` then
indexed the element type the compiler-synthesized handle always
carries - a user class never does, so the lowerer crashed with a
`KeyError` (the shape `import anyio` reaches through its own task
wrappers). The gate now discriminates on the elem parameterization:

- a user `Task` class compiles its own methods byte-exactly,
- the asyncio handle's methods still lower (the asyncio suites).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import write_case

ZIG = shutil.which("zig") is not None
needs_zig = pytest.mark.skipif(not ZIG, reason="zig not on PATH")

USER_TASK = """\
class Task:
    def __init__(self) -> None:
        self.x: int = 5

    def result(self) -> int:
        return self.x + 1

    def done(self) -> bool:
        return True

    def cancel(self) -> bool:
        return False

    def cancelled(self) -> bool:
        return self.x < 0


t = Task()
print(t.result())
print(t.done())
print(t.cancel())
print(t.cancelled())
"""


@needs_zig
def test_a_user_class_named_task_compiles_its_own_methods(tmp_path: Path) -> None:
    path = write_case(tmp_path, "user_task.py", USER_TASK)
    oracle = subprocess.run([sys.executable, str(path)], capture_output=True, text=True)
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "build",
            str(path),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(tmp_path / "user_task"),
        ],
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr[-2000:]
    ran = subprocess.run([str(tmp_path / "user_task")], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == oracle.stdout
