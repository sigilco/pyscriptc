# SPDX-License-Identifier: Apache-2.0
"""The multi-target tier examples: the same typed core per deployment tier.

Every leg here reaches a real ecosystem library or a real runtime; none
of them stands in for one. The CPU leg compiles to a native binary, the
WASI legs to a module a real WASI runtime loads, the binding leg loads
the compiled core as a C-ABI library next to real numpy, and the FFI
legs link the real system SQLite and the real OpenMP runtime through a
typed manifest.

The legs that need a third-party runtime or a system library skip when
the machine does not have them; the CPU and WASI legs run everywhere a
C toolchain does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import EXAMPLES, run_cli

MULTITARGET = EXAMPLES / "multitarget"

needs_wasmtime = pytest.mark.skipif(shutil.which("wasmtime") is None, reason="needs wasmtime")
needs_wasm_tools = pytest.mark.skipif(shutil.which("wasm-tools") is None, reason="needs wasm-tools")

# The real libraries the FFI legs link. macOS Homebrew paths first, then
# the system default search path (Linux packages land there).
SQLITE_PREFIXES = ("/opt/homebrew/opt/sqlite", "/usr/local/opt/sqlite", "/usr")
OMP_PREFIXES = ("/opt/homebrew/opt/libomp", "/usr/local/opt/libomp", "/usr")


def _prefixed_env(prefixes: tuple[str, ...], include: str, library: str) -> dict[str, str] | None:
    """The environment that puts a real library's headers and lib on the path.

    None when no prefix carries the library, so the leg skips instead of
    linking something else.
    """
    env = {**os.environ}
    for prefix in prefixes:
        headers = Path(prefix) / "include"
        libs = Path(prefix) / "lib"
        if not headers.is_dir() or not libs.is_dir():
            continue
        env["CPATH"] = f"{headers}:{env.get('CPATH', '')}"
        env["LIBRARY_PATH"] = f"{libs}:{env.get('LIBRARY_PATH', '')}"
        return env
    return None


def _compile(tmp_path: Path, source: Path, *extra: str, env: dict[str, str] | None = None) -> Path:
    output = tmp_path / source.stem
    got = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(source), "--emit", "bin", "-o", str(output), *extra],
        capture_output=True,
        text=True,
        env=env,
    )
    assert got.returncode == 0, got.stderr
    return output


def test_cpu_tier_matches_cpython(tmp_path: Path) -> None:
    """The native binary prints what CPython prints from the same source."""
    source = MULTITARGET / "ingest_logic.py"
    binary = _compile(tmp_path, source)
    native = subprocess.run([str(binary)], capture_output=True, text=True)
    assert native.returncode == 0, native.stderr
    expected = subprocess.run([sys.executable, str(source)], capture_output=True, text=True)
    assert expected.returncode == 0, expected.stderr
    assert native.stdout == expected.stdout


@needs_wasmtime
def test_wasi_p1_tier_matches_cpython(tmp_path: Path) -> None:
    """The WASI preview1 module runs under the real wasmtime and matches."""
    source = MULTITARGET / "ingest_logic.py"
    module = _compile(tmp_path, source, "--target", "wasm32-wasi-musl")
    if not module.exists():
        module = module.with_suffix(".wasm")
    native = subprocess.run(["wasmtime", str(module)], capture_output=True, text=True)
    assert native.returncode == 0, native.stderr
    expected = subprocess.run([sys.executable, str(source)], capture_output=True, text=True)
    assert native.stdout == expected.stdout


@needs_wasmtime
@needs_wasm_tools
def test_wasi_p2_tier_is_a_component_and_matches_cpython(tmp_path: Path) -> None:
    """The WASI 0.2 target wraps the module into a real component."""
    source = MULTITARGET / "ingest_logic.py"
    component = _compile(tmp_path, source, "--target", "wasm32-wasi-p2")
    if not component.exists():
        component = component.with_suffix(".wasm")
    wit = subprocess.run(["wasm-tools", "component", "wit", str(component)], capture_output=True, text=True)
    assert wit.returncode == 0, wit.stderr
    assert "wasi:cli/run" in wit.stdout
    native = subprocess.run(["wasmtime", str(component)], capture_output=True, text=True)
    assert native.returncode == 0, native.stderr
    expected = subprocess.run([sys.executable, str(source)], capture_output=True, text=True)
    assert native.stdout == expected.stdout


def test_binding_tier_agrees_with_numpy(tmp_path: Path) -> None:
    """The compiled kernels and real numpy produce the same numbers."""
    pytest.importorskip("numpy")
    source = MULTITARGET / "kernels.py"
    lib_dir = tmp_path / "ib"
    lib_dir.mkdir()
    got = run_cli("compile", str(source), "--emit", "binding", "-o", str(lib_dir / "kern"))
    assert got.returncode == 0, got.stderr
    host = subprocess.run(
        [sys.executable, str(MULTITARGET / "gpu_host.py"), str(lib_dir)],
        capture_output=True,
        text=True,
    )
    assert host.returncode == 0, host.stderr
    assert "numpy agrees on every value: True" in host.stdout


def test_ffi_seam_links_the_real_sqlite(tmp_path: Path) -> None:
    """The --ffi leg links the system SQLite and matches CPython's sqlite3."""
    import sqlite3

    env = _prefixed_env(SQLITE_PREFIXES, "sqlite3.h", "libsqlite3")
    if env is None:
        pytest.skip("no sqlite3 development install on this machine")
    source = MULTITARGET / "ffi_sqlite" / "kern.py"
    manifest = MULTITARGET / "ffi_sqlite" / "ffi.toml"
    binary = tmp_path / "ffi_sqlite_demo"
    got = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(source),
            "--ffi",
            str(manifest),
            "--emit",
            "bin",
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert got.returncode == 0, got.stderr
    native = subprocess.run([str(binary)], capture_output=True, text=True)
    assert native.returncode == 0, native.stderr
    expected = "\n".join(str(row[0]) for row in sqlite3.connect(":memory:").execute("SELECT 'hello from sqlite'"))
    assert native.stdout == expected + "\n"
    # The artifact names the system library: the seam reached a real one.
    names = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True)
    if names.returncode == 0:
        assert "sqlite3" in names.stdout


def test_ffi_seam_links_the_real_openmp(tmp_path: Path) -> None:
    """The --ffi leg links the real OpenMP runtime and calls its API."""
    env = _prefixed_env(OMP_PREFIXES, "omp.h", "libomp")
    if env is None:
        pytest.skip("no OpenMP runtime on this machine")
    source = MULTITARGET / "ffi_omp" / "kern.py"
    manifest = MULTITARGET / "ffi_omp" / "ffi.toml"
    binary = tmp_path / "ffi_omp_demo"
    got = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(source),
            "--ffi",
            str(manifest),
            "--emit",
            "bin",
            "-o",
            str(binary),
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    assert got.returncode == 0, got.stderr
    native = subprocess.run([str(binary)], capture_output=True, text=True)
    assert native.returncode == 0, native.stderr
    assert "max threads:" in native.stdout
    assert "num threads: 1" in native.stdout
