# SPDX-License-Identifier: Apache-2.0
"""Scalar list element access uses the inline bounds-checked lane (issue #2677)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import ENV, ROOT, compile_run, write_case

ACCESS = "\n".join(
    [
        "def main() -> int:",
        "    xs: list[int] = [10, 20, 30]",
        "    fs: list[float] = [1.5, 2.5]",
        "    bs: list[bool] = [True, False]",
        "    total = xs[0] + xs[-1] + int(fs[-2] * 2.0)",
        "    if bs[0] and not bs[-1]:",
        "        total += 1",
        "    xs[1] = 9",
        "    return total + xs[1] + xs[-2]",
        "",
    ]
)


def _compile_with_mir(tmp_path: Path, path: Path, mir: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "build",
            str(path),
            "--run",
            "--call",
            "main",
            "--args",
            "[]",
            "-o",
            str(tmp_path / "main"),
        ],
        cwd=ROOT,
        env={**ENV, "PYSC_MIR": mir},
        capture_output=True,
        text=True,
        encoding="latin-1",
    )


APPEND = "\n".join(
    [
        "def main() -> int:",
        "    xs: list[int] = []",
        "    for i in range(40):",
        "        xs.append(i)",
        "    before = 1 if 10 in xs else 0",
        "    xs.append(99)",
        "    xs[5] = 77",
        "    return before * 1000 + (1 if 99 in xs else 0) * 100 + (1 if 77 in xs else 0) * 10 + xs[-1]",
        "",
    ]
)


def test_scalar_list_reads_inline_in_the_mir_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_access.py", ACCESS)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "62\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call void @ps_seq_get(" not in llvm
    assert "call void @ps_seq_index_error()" in llvm


def test_scalar_list_reads_inline_in_the_direct_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_access.py", ACCESS)
    got = _compile_with_mir(tmp_path, path, "0")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "62\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "call void @ps_seq_get(" not in llvm
    assert "call void @ps_seq_index_error()" in llvm


def test_inline_read_keeps_the_index_error_contract(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    xs: list[int] = [1]",
            "    return xs[5]",
            "",
        ]
    )
    path = write_case(tmp_path, "oob.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 1
    assert got.stderr.strip() == "IndexError: list index out of range"


def test_scalar_list_writes_inline_in_the_mir_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_writes.py", ACCESS)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "62\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "Lps.seqset" in llvm
    assert "ps_seq_index_invalidate" in llvm


def test_scalar_list_writes_inline_in_the_direct_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_writes.py", ACCESS)
    got = _compile_with_mir(tmp_path, path, "0")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "62\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert ".seq.set.ok" in llvm
    assert "ps_seq_index_invalidate" in llvm
    # The direct lane still uses the runtime for the seven list-literal
    # construction cells; the later mutation write is the inline lane.
    assert llvm.count("call void @ps_seq_set(") == 7


def test_inline_write_invalidates_a_live_membership_index(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    xs: list[int] = []",
            "    for i in range(40):",
            "        xs.append(i)",
            "    before = 1 if 10 in xs else 0",
            "    xs[10] = 99",
            "    old = 1 if 10 in xs else 0",
            "    new = 1 if 99 in xs else 0",
            "    return before * 100 + old * 10 + new",
            "",
        ]
    )
    path = write_case(tmp_path, "indexed_write.py", source)
    for mir in ("1", "0"):
        got = _compile_with_mir(tmp_path, path, mir)
        assert got.returncode == 0, got.stderr
        assert got.stdout == "101\n"


def test_object_list_writes_keep_the_runtime_cell_copy(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    xs: list[object] = [1, 2]",
            "    xs.append(4)",
            "    xs[0] = 3",
            "    x = xs[0]",
            "    if isinstance(x, int):",
            "        return x",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "object_write.py", source)
    for mir in ("1", "0"):
        got = _compile_with_mir(tmp_path, path, mir)
        assert got.returncode == 0, got.stderr
        assert got.stdout == "3\n"
        llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
        inline_label = "seqset" if mir == "1" else ".seq.set"
        push_label = "seqpush" if mir == "1" else ".seq.push"
        assert inline_label not in llvm
        assert push_label not in llvm


def test_inline_write_keeps_the_index_error_contract(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    xs: list[int] = [1]",
            "    xs[5] = 2",
            "    return xs[0]",
            "",
        ]
    )
    path = write_case(tmp_path, "oob_write.py", source)
    for mir in ("1", "0"):
        got = _compile_with_mir(tmp_path, path, mir)
        assert got.returncode == 1
        assert got.stderr.strip() == "IndexError: list index out of range"


def test_scalar_list_appends_inline_spare_capacity_in_the_mir_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_appends.py", APPEND)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "1209\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert "Lps.seqpush" in llvm
    assert "call void @ps_seq_push" in llvm


def test_scalar_list_appends_inline_spare_capacity_in_the_direct_lane(tmp_path: Path) -> None:
    path = write_case(tmp_path, "scalar_appends.py", APPEND)
    got = _compile_with_mir(tmp_path, path, "0")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "1209\n"
    llvm = (tmp_path / "main.ll").read_text(encoding="utf-8")
    assert ".seq.push.fast" in llvm
    assert "call void @ps_seq_push" in llvm
