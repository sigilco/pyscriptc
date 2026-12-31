# SPDX-License-Identifier: Apache-2.0
"""Bytes-like hex keyword spellings keep CPython evaluation order."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_hex_keywords_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "hex_keywords.py",
        """
def sep() -> str:
    print("sep")
    return ":"


def count() -> int:
    print("count")
    return -2


def source() -> bytes:
    print("source")
    return b"abcdefg"


def main() -> int:
    print(b"abcdefg".hex(sep=":"))
    print(b"abcdefg".hex(sep="*", bytes_per_sep=2))
    print(b"abcdefg".hex(bytes_per_sep=-2, sep="*"))
    print(b"abcdefg".hex(sep=sep(), bytes_per_sep=count()))
    print(b"abcdefg".hex("*", bytes_per_sep=count()))
    print(bytearray(b"abcdefg").hex(bytes_per_sep=count(), sep=sep()))
    print(b"abcdefg".hex(bytes_per_sep=count()))
    print(bytearray(b"abcdefg").hex(bytes_per_sep=2))
    print(bytearray(b"abcdefg").hex(bytes_per_sep=count()))
    print(memoryview(b"abcdefg").hex(bytes_per_sep=count(), sep=sep()))
    print(source().hex(bytes_per_sep=count(), sep=sep()))
    print(memoryview(source()).hex(bytes_per_sep=count(), sep=sep()))
    sep_text = ":"
    def rebind_count() -> int:
        nonlocal sep_text
        print("rebind-count")
        sep_text = "*"
        return -2
    print(b"abcdefg".hex(sep=sep_text, bytes_per_sep=rebind_count()))
    raw = bytearray(b"abcdefg")
    digest = raw.hex(sep=b"$", bytes_per_sep=-2)
    raw[0] = 0
    print(digest, raw.hex())
    print(repr(b"abc".hex(sep="\\x00")))
    print(repr(bytearray(b"abc").hex(sep=b"\\x7f")))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert got.stdout == (
        "61:62:63:64:65:66:67\n"
        "61*6263*6465*6667\n"
        "6162*6364*6566*67\n"
        "sep\n"
        "count\n"
        "6162:6364:6566:67\n"
        "count\n"
        "6162*6364*6566*67\n"
        "count\n"
        "sep\n"
        "6162:6364:6566:67\n"
        "count\n"
        "61626364656667\n"
        "61626364656667\n"
        "count\n"
        "61626364656667\n"
        "count\n"
        "sep\n"
        "6162:6364:6566:67\n"
        "source\n"
        "count\n"
        "sep\n"
        "6162:6364:6566:67\n"
        "source\n"
        "count\n"
        "sep\n"
        "6162:6364:6566:67\n"
        "rebind-count\n"
        "6162:6364:6566:67\n"
        "6162$6364$6566$67 00626364656667\n"
        "'61\\x0062\\x0063'\n"
        "'61\\x7f62\\x7f63'\n"
        "0\n"
    )


def test_hex_keyword_shape_fences() -> None:
    mod = lower_source("def probe() -> str:\n    return b'abc'.hex(sep=':', unknown=1)\n")
    assert mod["fences"]
    assert "bytes.hex has no keyword 'unknown'" in mod["fences"][0]["message"]
    mod = lower_source("def probe() -> str:\n    return b'abc'.hex(':', sep='x')\n")
    assert mod["fences"]
    assert "bytes.hex got multiple values for argument 'sep'" in mod["fences"][0]["message"]
    mod = lower_source("def probe() -> str:\n    return bytearray(b'abc').hex(sep=58)\n")
    assert mod["fences"]
    assert "a bytearray.hex separator is a str or bytes" in mod["fences"][0]["message"]
    mod = lower_source("def probe() -> str:\n    return bytearray(b'abc').hex(bytes_per_sep='1')\n")
    assert mod["fences"]
    assert "bytearray.hex bytes_per_sep" in mod["fences"][0]["message"]


@needs_zig
def test_hex_keyword_validation_message(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "hex_keyword_invalid.py",
        """
def main() -> int:
    print("before")
    print(bytearray(b"abc").hex(sep=""))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode != 0
    assert got.stdout == "before\n"
    assert got.stderr == "ValueError: sep must be length 1.\n"
