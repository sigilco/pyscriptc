# SPDX-License-Identifier: Apache-2.0
"""The divergence ledger generator must not report success on a broken toolchain.

A broken C compiler makes every probe's compile fail; without the toolchain
check the generator would record every row as fenced and exit 0, presenting
a broken environment as a measurement (issue #1435). These tests run the
generator's entry points against a fake `clang` that answers `--version`
(bypassing the cheap identity probe) but fails every compile, and assert the
non-zero abort with a message naming the toolchain.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import scripts.gen_divergence_ledger as gen
from scripts.gen_divergence_ledger import (
    ROOT,
    ToolchainError,
    _fenced,
    check_toolchain,
    run_pyscriptc,
)

BROKEN_CLANG = textwrap.dedent(
    """\
    #!/bin/sh
    if [ "$1" = "--version" ]; then
      echo "fake clang version 0.0 (broken)"
      exit 0
    fi
    echo "clang: error: unable to execute command: unusable toolchain" >&2
    exit 1
    """
)

HELLO = 'print("hello")\n'


@pytest.fixture
def broken_cc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put a `clang` that fails every compile first on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "clang"
    script.write_text(BROKEN_CLANG)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("PYSC_CC", "clang")
    monkeypatch.delenv("PYSC_NO_CC_ID_CACHE", raising=False)


def test_broken_cc_aborts_run_pyscriptc(broken_cc, tmp_path: Path) -> None:
    probe = tmp_path / "hello.py"
    probe.write_text(HELLO)
    with pytest.raises(ToolchainError) as excinfo:
        run_pyscriptc(probe, tmp_path)
    assert "toolchain is broken" in str(excinfo.value)


def test_broken_cc_aborts_check_toolchain(broken_cc) -> None:
    with pytest.raises(ToolchainError) as excinfo:
        check_toolchain()
    assert "hello-world" in str(excinfo.value)


def test_generator_main_exits_nonzero_with_broken_cc(broken_cc) -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_divergence_ledger.py"), "--out", "/dev/null"],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode != 0
    assert "toolchain" in proc.stderr.lower()


def test_healthy_toolchain_passes_sanity() -> None:
    check_toolchain()


def test_compile_failure_without_ps_code_is_toolchain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A non-fence compile failure is never a row: it raises instead."""
    probe = tmp_path / "hello.py"
    probe.write_text(HELLO)
    monkeypatch.setattr(
        gen.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 1, b"", b"Segmentation fault (core dumped)"),
    )
    with pytest.raises(ToolchainError):
        run_pyscriptc(probe, tmp_path)


def test_zero_exit_without_binary_is_toolchain_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = tmp_path / "hello.py"
    probe.write_text(HELLO)
    monkeypatch.setattr(
        gen.subprocess,
        "run",
        lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, b"", b""),
    )
    with pytest.raises(ToolchainError):
        run_pyscriptc(probe, tmp_path)


def test_fenced_classifier() -> None:
    assert _fenced("note: this is the checker preflight; `compile --skip-check` bypasses it")
    assert _fenced("d.py:1:1: PS2002: fence")
    assert not _fenced("clang: error: linker command failed")
    assert not _fenced("Segmentation fault (core dumped)")
