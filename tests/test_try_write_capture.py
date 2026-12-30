# SPDX-License-Identifier: Apache-2.0
"""Try-region write captures with construction-provenance ownership.

A write through the outline env pointer is invisible to the parent MIR
ownership scan. Construction-only writes copy through shadow storage
instead: the shadow owns the incoming value, the outline's final
construction transfers back to the parent after `ps_try_call`, and the
parent's teardown discipline stays balanced. Borrowed writes and writes
whose object the outline reads stay on the conservative exclusion.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli

from pyscriptc.lower import lower_source
from pyscriptc.miremit import emit_llvm_mir
from pyscriptc.mirlower import lower_module


def _lower(source: str):
    return lower_module(lower_source(source, "case.py"))


def test_construction_write_marks_the_owned_capture() -> None:
    mir = _lower(
        "def probe() -> int:\n"
        "    xs: list[int] = [0]\n"
        "    try:\n"
        "        xs = [1, 2]\n"
        "    except ValueError:\n"
        "        pass\n"
        "    return len(xs)\n"
    )
    entries = [entry for fn in mir.functions for entry in fn.helpers.values() if entry.startswith("trypack ")]
    assert entries == ["trypack xs ;w xs ;ow xs"]


def test_borrowed_or_read_writes_do_not_mark_the_owned_capture() -> None:
    mir = _lower(
        "def probe() -> int:\n"
        "    xs: list[int] = [0]\n"
        "    ys: list[int] = [3]\n"
        "    try:\n"
        "        xs = ys\n"
        "    except ValueError:\n"
        "        pass\n"
        "    return len(xs)\n"
    )
    entries = [entry for fn in mir.functions for entry in fn.helpers.values() if entry.startswith("trypack ")]
    assert entries == ["trypack xs ys ;w xs"]

    mir = _lower(
        "def probe() -> int:\n"
        "    xs: list[int] = [0]\n"
        "    try:\n"
        "        xs = [1, 2]\n"
        "        n = len(xs)\n"
        "    except ValueError:\n"
        "        n = 0\n"
        "    return n + len(xs)\n"
    )
    entries = [entry for fn in mir.functions for entry in fn.helpers.values() if entry.startswith("trypack ")]
    assert entries == ["trypack n xs ;w n xs"]


def test_owned_write_copies_out_after_the_try_call() -> None:
    module = lower_source(
        "def probe() -> int:\n"
        "    xs: list[int] = [0]\n"
        "    try:\n"
        "        xs = [1, 2]\n"
        "    except ValueError:\n"
        "        pass\n"
        "    return len(xs)\n",
        "case.py",
    )
    llvm = emit_llvm_mir(module)
    assert "call void @ps_obj_retain" in llvm
    call_at = llvm.index("call i32 @ps_try_call")
    copyout_at = llvm.index("call void @ps_obj_release_rebind")
    assert call_at < copyout_at
    assert "call void @ps_obj_release" in llvm


def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    """The differential probe is byte-identical to CPython."""
    probe = Path(__file__).resolve().parents[1] / "probes" / "differential" / "try_write_capture_counting.py"
    out = str(tmp_path / "probe.bin")
    got = run_cli("compile", str(probe), "--skip-check", "--run", "--emit", "bin", "-o", out)
    expected = subprocess.run(
        [sys.executable, str(probe)],
        capture_output=True,
        text=True,
        encoding="latin-1",
        check=False,
    )
    assert (got.returncode, got.stdout, got.stderr) == (
        expected.returncode,
        expected.stdout,
        expected.stderr,
    )
