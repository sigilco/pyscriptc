# SPDX-License-Identifier: Apache-2.0
"""The pyscriptc-pty adapter: process management inside a real pseudo-terminal.

The surface is the pty management layer terminal-emulation consumers build
on: spawn a shell command inside a real pty, write input, drain output in
one FFI call, resize, wait for the exit code, kill the child's process
group. The pure-Python twin under `src/ptyio/` runs the same spelling on
CPython, so the probe programs here exercise one surface in both worlds.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "packaging" / "adapters" / "pyscriptc-pty"

ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

pytestmark = [
    pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH"),
    pytest.mark.skipif(sys.platform != "linux", reason="openpty is the posix terminal seam"),
]


def test_manifest_validates_under_load_manifest() -> None:
    ffi_manifest = pytest.importorskip("pyscriptc.ffi_manifest")
    manifest = ffi_manifest.load_manifest(ADAPTER / "ffi.toml")
    assert manifest.module == "ptyio"
    names = {entry.name for entry in manifest.functions}
    assert names == {"spawn", "read", "write", "resize", "wait_exit", "kill9", "close_fd"}


def test_pyi_surface_matches_the_manifest() -> None:
    manifest = tomllib.loads((ADAPTER / "ffi.toml").read_text(encoding="utf-8"))
    pyi = (ADAPTER / "ptyio.pyi").read_text(encoding="utf-8")
    for entry in manifest["fn"]:
        assert f"def {entry['name']}(" in pyi, entry["name"]


def _build(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    binary = tmp_path / f"{name}.bin"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(path),
            "--ffi",
            str(ADAPTER / "ffi.toml"),
            "--emit",
            "bin",
            "-o",
            str(binary),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    return binary


ECHO_PROBE = """
import ptyio

fd: int = ptyio.spawn("printf 'line1\\\\nline2\\\\n'; exit 3", 80, 24)
out: str = ptyio.read(fd).decode("utf-8")
print("has line1:", "line1" in out)
print("has line2:", "line2" in out)
print("exit:", ptyio.wait_exit(fd))
ptyio.close_fd(fd)

fd2: int = ptyio.spawn("cat", 80, 24)
n: int = ptyio.write(fd2, b"roundtrip\\n")
out2: str = ptyio.read(fd2).decode("utf-8")
print("write n:", n > 0)
print("echo:", "roundtrip" in out2)
ptyio.resize(fd2, 120, 40)
ptyio.kill9(fd2)
ptyio.close_fd(fd2)
print("done")
"""


def test_compiled_spawn_echo_exit_end_to_end(tmp_path: Path) -> None:
    """The compiled binary spawns, exchanges bytes, resizes, kills, exits."""
    binary = _build(tmp_path, "ptyecho", ECHO_PROBE)
    ran = subprocess.run([str(binary)], capture_output=True, timeout=60, cwd=tmp_path)
    out = ran.stdout.decode("utf-8", "replace")
    assert ran.returncode == 0, ran.stderr.decode("utf-8", "replace")
    assert "has line1: True" in out, out
    assert "has line2: True" in out, out
    assert "exit: 3" in out, out
    assert "write n: True" in out, out
    assert "echo: True" in out, out
    assert "done" in out, out


def test_cpython_twin_runs_the_same_probe(tmp_path: Path) -> None:
    """The identical spelling runs on CPython through the pure-Python twin."""
    path = tmp_path / "ptyecho.py"
    path.write_text(ECHO_PROBE, encoding="utf-8")
    ran = subprocess.run(
        [sys.executable, str(path)],
        capture_output=True,
        timeout=60,
        cwd=tmp_path,
        env=ENV,
    )
    out = ran.stdout.decode("utf-8", "replace")
    assert ran.returncode == 0, ran.stderr.decode("utf-8", "replace")
    assert "has line1: True" in out, out
    assert "exit: 3" in out, out
    assert "echo: True" in out, out
