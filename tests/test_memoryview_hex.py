# SPDX-License-Identifier: Apache-2.0
"""Direct memoryview hex digests reuse the contiguous bytes lanes."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_memoryview_hex_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "memoryview_hex.py",
        """
def payload() -> bytes:
    print("payload")
    return b"\\x1a\\x2b\\x30"


def main() -> int:
    print(memoryview(b"\\x1a\\x2b\\x30").hex())
    print(memoryview(payload()).hex())
    raw = bytearray(b"\\x00\\xffabc")
    digest = memoryview(raw).hex()
    raw[0] = 65
    print(digest, raw.hex())
    print(repr(memoryview(bytearray()).hex()))
    print(repr(memoryview(b"").hex()))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert got.stdout == "1a2b30\npayload\n1a2b30\n00ff616263 41ff616263\n''\n''\n0\n"


def test_memoryview_hex_wrong_source_fences() -> None:
    mod = lower_source("def probe() -> str:\n    return memoryview('x').hex()\n")
    assert mod["fences"]
    assert "memoryview hex digests are lowered for bytes or bytearray sources" in mod["fences"][0]["message"]
