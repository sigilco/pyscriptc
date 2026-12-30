# SPDX-License-Identifier: Apache-2.0
"""The structured worker-pool veneer end to end (issue #2751)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.emit.llvm._driver import refuse_unsupported_target
from pyscriptc.errors import IRError
from pyscriptc.llvm import emit_llvm
from pyscriptc.lower import lower_file, lower_source

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
PROBE = ROOT / "probes" / "differential" / "pool_map.py"


def _compile(path: Path, out: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(out), *extra],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )


def test_pool_map_probe_matches_cpython(tmp_path: Path) -> None:
    expected = subprocess.run([sys.executable, str(PROBE)], capture_output=True, text=True, env=ENV)
    built = _compile(PROBE, tmp_path / "pool_map")
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(tmp_path / "pool_map")], capture_output=True, text=True, timeout=5)
    assert (ran.stdout, ran.stderr, ran.returncode) == (expected.stdout, expected.stderr, expected.returncode)
    assert "texts ['AA', 'B', 'CCC']" in ran.stdout


def test_pool_map_output_order_is_stable_across_worker_interleavings(tmp_path: Path) -> None:
    built = _compile(PROBE, tmp_path / "pool_map_stable")
    assert built.returncode == 0, built.stderr
    outputs: set[str] = set()
    for _ in range(12):
        ran = subprocess.run([str(tmp_path / "pool_map_stable")], capture_output=True, text=True, timeout=5)
        assert ran.returncode == 0, ran.stderr
        outputs.add(ran.stdout)
    assert len(outputs) == 1


def test_pool_map_starargs_spelling_fences_instead_of_breaking_the_island(tmp_path: Path) -> None:
    source = tmp_path / "starargs.py"
    source.write_text(
        "from pyscriptc import pool_map\n"
        "def inc(x: int) -> int:\n"
        "    return x + 1\n"
        "args: tuple[object, list[int], int] = (inc, [1, 2], 2)\n"
        "print(pool_map(inc, *args[1:], workers=2))\n",
        encoding="utf-8",
    )
    module, _ = lower_file(str(source))
    assert any(
        fence["code"] == "PS2002" and "pool_map takes fn, xs and workers" in fence["message"]
        for fence in module["fences"]
    )


def test_wasm_target_refuses_pool_map_threads() -> None:
    module, _ = lower_file(str(PROBE))
    text = emit_llvm(module, standalone=True, wasm=True)
    with pytest.raises(IRError, match="no working pthreads"):
        refuse_unsupported_target(text, "wasm32-wasi-musl")
    assert "ps_thread_start" in text


def test_pool_map_bad_arity_fences_instead_of_falling_back() -> None:
    module = lower_source(
        """\
from pyscriptc import pool_map


def square(value: int) -> int:
    return value * value


print(pool_map(square, [1]))
""",
        filename="pool_bad.py",
    )
    assert any(f["code"] == "PS2002" and "fn, xs and workers" in f["message"] for f in module["fences"])
