# SPDX-License-Identifier: Apache-2.0
"""The str constructor accepts its object/encoding/errors keyword slots."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_str_constructor_keywords_are_strict_native(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "constructor_keywords.py",
        """
def payload() -> bytes:
    print("payload")
    return b"foo"


def text() -> str:
    print("text")
    return "plain"


def main() -> int:
    print(repr(str(object=text())))
    print(repr(str(object=payload(), encoding="utf-8")))
    print(repr(str(b"foo", errors="strict")))
    print(repr(str(object=b"foo", errors="strict")))
    print(repr(str(bytearray(b"bar"), encoding="utf-8")))
    print(repr(str(b"positional", "utf-8", "strict")))
    print(repr(str(object=b"ascii", encoding="ascii", errors="strict")))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


@needs_zig
def test_str_memoryview_constructor_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "str_memoryview.py",
        """
def payload() -> bytes:
    print("payload")
    return b"through a function"


def main() -> int:
    print(repr(str(memoryview(b"character buffers are decoded to unicode"), "utf-8", "strict")))
    print(repr(str(memoryview(payload()), encoding="utf-8")))
    print(repr(str(object=memoryview(bytearray(b"keyword object")), encoding="utf-8", errors="strict")))
    raw = bytearray(b"abc")
    decoded = str(memoryview(raw), "utf-8")
    raw[0] = 120
    print(decoded, raw.decode())
    print(repr(str(memoryview(bytearray()), "utf8")))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_str_memoryview_constructor_wrong_source_fences() -> None:
    mod = lower_source("def probe() -> str:\n    return str(memoryview('x'), encoding='utf-8')\n")
    assert mod["fences"]
    assert "memoryview str decoding inputs are lowered for bytes or bytearray sources" in mod["fences"][0]["message"]


def test_str_constructor_unsupported_keyword_spellings_still_fence() -> None:
    for source, needle in (
        (
            "def probe() -> str:\n    return str(object=b'x', errors='replace')\n",
            "strict error policy",
        ),
        (
            "def probe() -> str:\n    return str(object=b'x', encoding='utf-16')\n",
            "utf-8, latin-1 and ascii",
        ),
        (
            "def probe() -> str:\n    return str(object='x', encoding='utf-8')\n",
            "bytes or bytearray",
        ),
        (
            "def probe() -> str:\n    return str(object=b'x', unknown=1)\n",
            "no keyword 'unknown'",
        ),
    ):
        mod = lower_source(source)
        assert mod["fences"], source
        assert needle in mod["fences"][0]["message"], source
