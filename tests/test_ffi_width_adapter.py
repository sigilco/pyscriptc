# SPDX-License-Identifier: Apache-2.0
"""The pyscriptc-width adapter: terminal cell widths from the unicode-width
crate, embedded through the wasm2c pipeline (issue #1881).

The pilot of the wasm manifest lane: a real Rust-authored codec-class
dependency compiled to wasm32-unknown-unknown, transpiled build-time-only
through wasm2c, and compiled straight into the consumer binary — no wasm
runtime beyond the vendored wasm-rt support files, no sandbox cost at
service granularity. The pure-Python twin under `src/wcwidth/` runs the
same spelling on CPython.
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
ADAPTER = ROOT / "packaging" / "adapters" / "pyscriptc-width"

ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}

pytestmark = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


def test_manifest_validates_under_load_manifest() -> None:
    ffi_manifest = pytest.importorskip("pyscriptc.ffi_manifest")
    manifest = ffi_manifest.load_manifest(ADAPTER / "ffi.toml")
    assert manifest.module == "wcwidth"
    names = {entry.name for entry in manifest.functions}
    assert names == {"width_str", "width_char"}


def test_pyi_surface_matches_the_manifest() -> None:
    manifest = tomllib.loads((ADAPTER / "ffi.toml").read_text(encoding="utf-8"))
    pyi = (ADAPTER / "wcwidth.pyi").read_text(encoding="utf-8")
    for entry in manifest["fn"]:
        assert f"def {entry['name']}(" in pyi, entry["name"]


PROBE = """
import wcwidth

print("ascii:", wcwidth.width_str("hello"))
print("wide:", wcwidth.width_str("你好"))
print("mixed:", wcwidth.width_str("hi你好"))
print("control:", wcwidth.width_char(7))
print("latin:", wcwidth.width_char(233))
print("cjk:", wcwidth.width_char(20320))
print("emoji:", wcwidth.width_char(128512))
print("zwj:", wcwidth.width_char(8205))
print("nbsp:", wcwidth.width_char(160))
print("surrogate:", wcwidth.width_char(55296))
"""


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
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    return binary


def test_compiled_widths_match_the_cpython_twin(tmp_path: Path) -> None:
    """The byte-exact row: the compiled crate and the twin agree everywhere."""
    binary = _build(tmp_path, "widths", PROBE)
    compiled = subprocess.run([str(binary)], capture_output=True, timeout=60, cwd=tmp_path)
    assert compiled.returncode == 0, compiled.stderr.decode("utf-8", "replace")
    path = tmp_path / "widths_oracle.py"
    path.write_text(PROBE, encoding="utf-8")
    oracle = subprocess.run([sys.executable, str(path)], capture_output=True, timeout=60, env=ENV)
    assert oracle.returncode == 0, oracle.stderr.decode("utf-8", "replace")
    assert compiled.stdout == oracle.stdout
    # and the answers themselves are the UAX #11 truths, not a shared mistake
    out = compiled.stdout.decode("utf-8")
    assert "ascii: 5" in out
    assert "wide: 4" in out
    assert "emoji: 2" in out
    assert "surrogate: -1" in out


def test_width_queries_are_pure_across_calls(tmp_path: Path) -> None:
    """The resident guest instance answers repeated mixed queries correctly."""
    source = """
import wcwidth

total: int = 0
words: list[str] = ["a", "你", "abc", "你好", "x"]
for w in words:
    total = total + wcwidth.width_str(w)
print("total:", total)
print("again:", wcwidth.width_str("hello"))
"""
    binary = _build(tmp_path, "widthloop", source)
    ran = subprocess.run([str(binary)], capture_output=True, timeout=60, cwd=tmp_path)
    assert ran.returncode == 0, ran.stderr.decode("utf-8", "replace")
    out = ran.stdout.decode("utf-8")
    assert "total: 11" in out, out
    assert "again: 5" in out, out
