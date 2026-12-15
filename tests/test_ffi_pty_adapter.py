# SPDX-License-Identifier: Apache-2.0
"""The pyscriptc-pty adapter: posix pseudo-terminals through one thin shim.

The pyscriptc port of espetro/ptylib's syscall shape: forkpty+execvpe spawn
with full argv/env/cwd control, drain-in-one-crossing reads, TIOCSWINSZ
resize, WNOHANG reaping, signal and process-group kill. The ctypes twin
under `src/ptyio_low/` drives a shared build of the same shim, and the
`ptylib` composer package runs one spelling in both worlds.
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

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="forkpty is the posix terminal seam")


def test_manifest_validates_under_load_manifest() -> None:
    ffi_manifest = pytest.importorskip("pyscriptc.ffi_manifest")
    manifest = ffi_manifest.load_manifest(ADAPTER / "ffi.toml")
    assert manifest.module == "ptyio_low"
    names = {entry.name for entry in manifest.functions}
    assert names == {
        "spawn_pty",
        "read_pty",
        "write_pty",
        "resize_pty",
        "close_pty",
        "reap_pty",
        "kill_pty",
        "kill_group_pty",
    }


def test_pyi_surface_matches_the_manifest() -> None:
    manifest = tomllib.loads((ADAPTER / "ffi.toml").read_text(encoding="utf-8"))
    pyi = (ADAPTER / "ptyio_low.pyi").read_text(encoding="utf-8")
    for entry in manifest["fn"]:
        assert f"def {entry['name']}(" in pyi, entry["name"]


PROGRAM = """import time

from ptylib import spawn


def drain_until(p, marker, tries=200):
    out = b""
    for _ in range(tries):
        out += p.read()
        if marker in out:
            return out
        time.sleep(0.05)
    return out


p = spawn("/bin/sh", [], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
p.write(b"echo ci-roundtrip-ok\\n")
out = drain_until(p, b"ci-roundtrip-ok")
print("echo:", b"ci-roundtrip-ok" in out)
p.write(b"exit 42\\n")
ok = p.wait()
print("exit:", ok, p.exit_code, p.signal)
p.close()

q = spawn("/bin/sh", [], "/tmp", 80, 24, {"PATH": "/usr/bin:/bin", "TERM": "xterm"})
q.write(b"echo pacing\\n")
drain_until(q, b"pacing")
q.kill_group(9)
ok = q.wait()
print("kill:", ok, q.signal)
q.close()
"""


def _stage_program(tmp_path: Path) -> Path:
    prog = tmp_path / "ptyprog"
    prog.mkdir()
    dst = prog / "ptylib"
    dst.mkdir()
    for name in os.listdir(ROOT / "src" / "ptylib"):
        if name.endswith(".py"):
            shutil.copy(ROOT / "src" / "ptylib" / name, dst / name)
    (prog / "__main__.py").write_text(PROGRAM, encoding="utf-8")
    return prog


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
def test_compiled_session_end_to_end(tmp_path: Path) -> None:
    """The compiled binary spawns, round-trips, reaps the exact exit code
    and the group-kill signal."""
    prog = _stage_program(tmp_path)
    binary = tmp_path / "ptyprog.bin"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(prog),
            "--skip-check",
            "--emit",
            "bin",
            "--ffi",
            str(ADAPTER / "ffi.toml"),
            "-o",
            str(binary),
        ],
        capture_output=True,
        timeout=600,
        env=ENV,
    )
    assert proc.returncode == 0, proc.stderr.decode()[-1500:]
    run = subprocess.run([str(binary)], capture_output=True, timeout=120)
    assert run.returncode == 0, run.stderr.decode()[-300:]
    out = run.stdout.decode()
    assert "echo: True" in out
    assert "exit: True 42 0" in out
    assert "kill: True 9" in out


def _build_shared_shim(tmp_path: Path) -> Path:
    cc = shutil.which("zig") or shutil.which("gcc") or shutil.which("cc")
    assert cc is not None, "no C compiler for the twin shim"
    out = tmp_path / "libpty-shim.so"
    runtime = ROOT / "src" / "pyscriptc" / "runtime"
    if shutil.which("zig"):
        cmd = [cc, "cc", "-shared", "-fPIC", "-O2"]
    else:
        cmd = [cc, "-shared", "-fPIC", "-O2"]
    proc = subprocess.run(
        cmd
        + [
            "-o",
            str(out),
            str(ADAPTER / "ps_ffi_pty.c"),
            str(ADAPTER / "ps_rt_stub.c"),
            "-I",
            str(runtime),
            "-lutil",
        ],
        capture_output=True,
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr.decode()[-500:]
    return out


def test_cpython_twin_runs_the_same_session(tmp_path: Path) -> None:
    """The ctypes twin drives the same transcript interpreted."""
    shim = _build_shared_shim(tmp_path)
    env = dict(ENV)
    env["PTYIO_SHARED"] = str(shim)
    probe = tmp_path / "probe.py"
    probe.write_text(PROGRAM, encoding="utf-8")
    run = subprocess.run([sys.executable, str(probe)], capture_output=True, timeout=120, env=env)
    assert run.returncode == 0, run.stderr.decode()[-500:]
    out = run.stdout.decode()
    assert "echo: True" in out
    assert "exit: True 42 0" in out
    assert "kill: True 9" in out
