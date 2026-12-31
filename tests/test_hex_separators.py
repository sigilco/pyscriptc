# SPDX-License-Identifier: Apache-2.0
"""Bytes-like hex separators group bytes in CPython's direction."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_hex_separators_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "hex_separators.py",
        """
def sep() -> str:
    print("sep")
    return ":"


def count() -> int:
    print("count")
    return -2


def main() -> int:
    print(b"abcdef".hex())
    print(b"abcdef".hex(":"))
    print(b"abcdef".hex(":", 0))
    print(b"abcdef".hex(":", 2))
    print(b"abcdefg".hex(":", 2))
    print(b"abcdefg".hex(":", -2))
    print(b"abcdef".hex(b"$", -2))
    print(b"abc".hex(":", 4))
    print(b"abc".hex(":", -4))
    print(repr(b"abc".hex("\\x00")))
    print(repr(b"abc".hex(b"\\x7f")))
    print(b"abcdefg".hex(sep(), count()))
    raw = bytearray(b"abcdefg")
    digest = raw.hex(":", 2)
    raw[0] = 0
    print(digest, raw.hex())
    print(memoryview(b"abcdefg").hex(":", 2))
    view_raw = bytearray(b"abcdefg")
    view_digest = memoryview(view_raw).hex(b"*", -2)
    view_raw[0] = 0
    print(view_digest, view_raw.hex())
    print(repr(b"".hex(":", 2)))
    print(repr(bytearray().hex(":")))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")
    assert got.stdout == (
        "616263646566\n"
        "61:62:63:64:65:66\n"
        "616263646566\n"
        "6162:6364:6566\n"
        "61:6263:6465:6667\n"
        "6162:6364:6566:67\n"
        "6162$6364$6566\n"
        "616263\n"
        "616263\n"
        "'61\\x0062\\x0063'\n"
        "'61\\x7f62\\x7f63'\n"
        "sep\n"
        "count\n"
        "6162:6364:6566:67\n"
        "61:6263:6465:6667 00626364656667\n"
        "61:6263:6465:6667\n"
        "6162*6364*6566*67 00626364656667\n"
        "''\n"
        "''\n"
        "0\n"
    )


@needs_zig
@pytest.mark.parametrize(
    ("separator", "message"),
    [
        ("''", "sep must be length 1."),
        ("'xx'", "sep must be length 1."),
        ("'é'", "sep must be ASCII."),
        ("b'\\xff'", "sep must be ASCII."),
    ],
)
def test_hex_separator_validation_messages(tmp_path: Path, separator: str, message: str) -> None:
    path = write_case(
        tmp_path,
        "hex_separator_invalid.py",
        f"""
def main() -> int:
    print("before")
    print(b"abc".hex({separator}))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode != 0
    assert got.stdout == "before\n"
    assert got.stderr == f"ValueError: {message}\n"


def test_hex_separator_shape_fences() -> None:
    mod = lower_source("def probe() -> str:\n    return b'abc'.hex(sep=':')\n")
    assert mod["fences"]
    assert "keyword" in mod["fences"][0]["message"]
    mod = lower_source("def probe() -> str:\n    return bytearray(b'abc').hex(':', 1, 2)\n")
    assert mod["fences"]
    assert "bytearray.hex expects 0 to 2 argument(s)" in mod["fences"][0]["message"]
    mod = lower_source("def probe() -> str:\n    return bytearray(b'abc').hex(58)\n")
    assert mod["fences"]
    assert "a bytearray.hex separator is a str or bytes" in mod["fences"][0]["message"]
