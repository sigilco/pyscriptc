# SPDX-License-Identifier: Apache-2.0
"""Narrow constant-header and ARC elision for immortal str/bytes bindings (issue #2765)."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from tests.test_gates import ENV, ROOT, compile_run, write_case

from pyscriptc.emit._immortal import constant_str_binding_facts

CONSTANT_LOOP = "\n".join(
    [
        "def bench(n: int) -> int:",
        '    version: str = "abcdefghijklmnopqrstuvwxyz"',
        "    total: int = 0",
        "    i: int = 0",
        "    while i < n:",
        "        total = total + len(version)",
        '        same: bool = "x" == "x"',
        "        if same:",
        "            total = total + 1",
        "        i = i + 1",
        "    return total",
        "",
    ]
)

REBOUND_LOOP = "\n".join(
    [
        "def bench(n: int) -> int:",
        '    version: str = "abc"',
        '    version = version + "def"',
        "    total: int = 0",
        "    i: int = 0",
        "    while i < n:",
        "        total = total + len(version)",
        "        i = i + 1",
        "    return total",
        "",
    ]
)

CLOSURE_LOOP = "\n".join(
    [
        "def outer(n: int) -> int:",
        '    word: str = "abc"',
        "    def rebind() -> None:",
        "        nonlocal word",
        '        word = "xyz"',
        "    rebind()",
        "    total: int = 0",
        "    i: int = 0",
        "    while i < n:",
        "        total = total + len(word)",
        "        i = i + 1",
        "    return total",
        "",
    ]
)


def _compile_llvm(tmp_path: Path, source: str, mir: str | None = None) -> str:
    path = write_case(tmp_path, "case.py", source)
    out = tmp_path / "case.ll"
    env = dict(ENV)
    if mir is not None:
        env["PYSC_MIR"] = mir
    got = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "llvm", "--skip-check", "-o", str(out)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert got.returncode == 0, got.stderr
    return out.read_text(encoding="utf-8")


def _function_body(llvm: str, name: str) -> str:
    start = llvm.index(f"define i64 @{name}(")
    end = llvm.index("\n}\n", start)
    return llvm[start:end]


def test_single_assignment_constant_string_loop_elides_constant_overhead_in_mir_lane(tmp_path: Path) -> None:
    llvm = _compile_llvm(tmp_path, CONSTANT_LOOP, mir="1")
    body = _function_body(llvm, "bench")
    assert "call void @ps_rt_str_retain" not in body
    assert "call void @ps_rt_str_release" not in body
    assert "call void @ps_str_counts" not in body


def test_single_assignment_constant_string_loop_elides_constant_overhead_in_direct_lane(tmp_path: Path) -> None:
    llvm = _compile_llvm(tmp_path, CONSTANT_LOOP, mir="0")
    body = _function_body(llvm, "bench")
    assert "call void @ps_rt_str_retain" not in body
    assert "call void @ps_rt_str_release" not in body
    assert "call void @ps_str_counts" not in body


def test_rebound_string_keeps_counted_reads(tmp_path: Path) -> None:
    llvm = _compile_llvm(tmp_path, REBOUND_LOOP, mir="1")
    body = _function_body(llvm, "bench")
    assert "call void @ps_rt_str_retain" in body
    assert "call void @ps_rt_str_release" in body
    assert "call void @ps_str_counts" in body


def test_closure_rebindable_string_keeps_counted_reads(tmp_path: Path) -> None:
    llvm = _compile_llvm(tmp_path, CLOSURE_LOOP, mir="1")
    body = _function_body(llvm, "outer")
    assert "call void @ps_rt_str_retain" in body
    assert "call void @ps_rt_str_release" in body
    assert "call void @ps_str_counts" in body


def test_rebound_parameter_string_keeps_counted_reads(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def bench(word: str, flag: bool) -> int:",
            "    if flag:",
            '        word = "abc"',
            "    return len(word)",
            "",
        ]
    )
    for mir in ("1", "0"):
        llvm = _compile_llvm(tmp_path, source, mir=mir)
        body = _function_body(llvm, "bench")
        assert "call void @ps_rt_str_retain" in body
        assert "call void @ps_rt_str_release" in body
        assert "call void @ps_str_counts" in body


def test_constant_string_index_elides_immortal_source_overhead(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def bench() -> int:",
            '    word: str = "abc"',
            "    return len(word[1])",
            "",
        ]
    )
    for mir in ("1", "0"):
        llvm = _compile_llvm(tmp_path, source, mir=mir)
        body = _function_body(llvm, "bench")
        match = re.search(r"call void @ps_str_get\([^\n]*ptr (%t\d+),", body)
        assert match is not None
        source_ptr = match.group(1)
        assert "call void @ps_rt_str_retain" not in body
        assert f"call void @ps_rt_str_release(ptr {source_ptr})" not in body


def test_exception_handler_binding_counts_as_a_write() -> None:
    fn = {
        "params": [],
        "locals": [{"name": "word", "type": {"kind": "str"}}],
        "body": [
            {
                "kind": "assign",
                "target": "word",
                "value": {"kind": "const", "value": "abc", "type": {"kind": "str"}},
            },
            {"kind": "try", "body": [], "handlers": [{"bind": "word", "body": []}]},
        ],
    }
    assert constant_str_binding_facts(fn, set()) == {}


def test_constant_string_loop_preserves_output(tmp_path: Path) -> None:
    path = write_case(tmp_path, "bench.py", CONSTANT_LOOP)
    got = compile_run(tmp_path, path, "bench", "[5]")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "135\n"
