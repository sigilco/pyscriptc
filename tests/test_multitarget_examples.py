# SPDX-License-Identifier: Apache-2.0
"""The multi-target tier examples: the same typed core per deployment tier.

Every leg here reaches a real ecosystem library or a real runtime where
the platform has one. The CPU leg compiles to a native binary, the
WASI legs to a module a real WASI runtime loads, the binding leg loads
the compiled core as a C-ABI library next to real numpy, and the FFI
legs link the real system SQLite and the real OpenMP runtime through a
typed manifest. The vector leg reaches real Accelerate on macOS and uses
its scalar fallback elsewhere, which is what lets the target-scoped
framework link run in both lanes.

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


def _library_paths(prefixes: tuple[str, ...], include: str, library: str) -> tuple[Path, Path] | None:
    """The (header dir, library dir) pair of a real install, or None."""
    for prefix in prefixes:
        root = Path(prefix)
        # Header and library live in unrelated trees in the distro layouts:
        # Debian's libomp puts the header under lib/llvm-N/lib/clang/*/include
        # and the library under lib/llvm-N/lib, while a Homebrew prefix keeps
        # the flat include/ + lib/ pair.
        # gcc's omp.h is a self-contained user-grade header; the clang
        # resource copy is the compiler's own artifact and its include
        # chain poisons the standard headers on some toolchains, so the
        # probe prefers it last.
        header_dirs = [root / "include"]
        header_dirs += sorted(root.glob("lib/gcc/*/*/include"))
        header_dirs += sorted(root.glob("lib/llvm-*/lib/clang/*/include"))
        lib_dirs = [root / "lib"]
        lib_dirs += sorted(root.glob("lib/llvm-*/lib"))
        lib_dirs += sorted(root.glob("lib/*-linux-gnu"))
        header_hit = next((d for d in header_dirs if (d / include).is_file()), None)
        # A linker input is the exact lib<name>.so/.a/.dylib: the runtime's
        # versioned libomp.so.5 without the dev symlink is not linkable.
        linkable = (f"{library}.so", f"{library}.a", f"{library}.dylib")
        lib_hit = next((d for d in lib_dirs if d.is_dir() and any((d / name).exists() for name in linkable)), None)
        if header_hit is None or lib_hit is None:
            continue
        return header_hit, lib_hit
    return None


def _prefixed_env(prefixes: tuple[str, ...], include: str, library: str) -> dict[str, str] | None:
    """The environment that puts a real library's headers and lib on the path.

    None when no prefix carries the library, so the leg skips instead of
    linking something else.
    """
    paths = _library_paths(prefixes, include, library)
    if paths is None:
        return None
    header_hit, lib_hit = paths
    env = {**os.environ}
    env["CPATH"] = f"{header_hit}:{env.get('CPATH', '')}"
    env["LIBRARY_PATH"] = f"{lib_hit}:{env.get('LIBRARY_PATH', '')}"
    return env


def _staged_seam(tmp_path: Path, seam: str, header_dir: Path, lib_dir: Path) -> tuple[Path, Path]:
    """A copy of the seam whose manifest names this machine's install.

    The committed ffi.toml carries the Homebrew spelling; the linker does
    not read LIBRARY_PATH, so the test rewrites lib_dirs/include_dirs into
    a staged copy instead of patching the example per platform.
    """
    stage = tmp_path / seam
    stage.mkdir()
    source_dir = MULTITARGET / seam
    shutil.copy2(source_dir / "kern.py", stage / "kern.py")
    shutil.copy2(source_dir / "adapter.c", stage / "adapter.c")
    import re

    toml = (source_dir / "ffi.toml").read_text(encoding="utf-8")
    toml = re.sub(r"lib_dirs = \[[^\]]*\]", f'lib_dirs = ["{lib_dir}"]', toml)
    toml = re.sub(r"include_dirs = \[[^\]]*\]", f'include_dirs = ["{header_dir}"]', toml)
    manifest = stage / "ffi.toml"
    manifest.write_text(toml, encoding="utf-8")
    return stage / "kern.py", manifest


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
    # otool is the macOS spelling; Linux answers the same question with ldd.
    if sys.platform == "darwin":
        names = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True)
    else:
        names = subprocess.run(["ldd", str(binary)], capture_output=True, text=True)
    if names.returncode == 0:
        assert "sqlite3" in names.stdout


def test_ffi_seam_links_the_real_openmp(tmp_path: Path) -> None:
    """The --ffi leg links the real OpenMP runtime and calls its API."""
    paths = _library_paths(OMP_PREFIXES, "omp.h", "libomp")
    if paths is None:
        pytest.skip("no OpenMP runtime on this machine")
    header_dir, lib_dir = paths
    env = _prefixed_env(OMP_PREFIXES, "omp.h", "libomp")
    source, manifest = _staged_seam(tmp_path, "ffi_omp", header_dir, lib_dir)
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


def test_ffi_seam_links_the_real_accelerate_framework(tmp_path: Path) -> None:
    """A target-scoped framework manifest links on macOS and stays linkable elsewhere."""
    source = MULTITARGET / "ffi_veclib" / "kern.py"
    manifest = MULTITARGET / "ffi_veclib" / "ffi.toml"
    debug = tmp_path / "veclib-debug"
    binary = _compile(tmp_path, source, "--ffi", str(manifest), "--debug-dir", str(debug))
    cc_sh = (debug / "cc.sh").read_text(encoding="utf-8")
    if sys.platform == "darwin":
        assert "-framework Accelerate" in cc_sh
    else:
        assert "-framework Accelerate" not in cc_sh
    native = subprocess.run([str(binary)], capture_output=True, text=True)
    assert native.returncode == 0, native.stderr
    assert native.stdout == "vmul: [5.0, 12.0, 21.0, 32.0]\nsum: 10.0\n"
    if sys.platform == "darwin":
        names = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True)
        if names.returncode == 0:
            assert "Accelerate.framework" in names.stdout
