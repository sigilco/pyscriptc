# SPDX-License-Identifier: Apache-2.0
"""The expression parser against the CPython ast oracle (#2366).

Every case parses through the subset parser and dumps through the
generated node store; the oracle is `ast.dump(ast.parse(...))` on the same
source. Byte-exact equality is the only acceptance. The compile-native
receipt compiles the merged driver zero-island and re-checks a probe.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from pyscriptc.parser import nodes as N  # noqa: E402
from pyscriptc.parser.parser import parse_err, parse_module  # noqa: E402

CASES = [
    "x = 1",
    "x = 1 + 2 * 3",
    "x = (1 + 2) * 3",
    "x = -2 ** 2",
    "x = 2 ** -3",
    "x = a if b else c",
    "x = a < b < c",
    "x = not a and b or c",
    "x = [1, 2, 3]",
    "x = [i for i in range(10) if i % 2]",
    "x = [i for i in a for j in b if i if j]",
    "x = {a: 1, 'b': 2}",
    "x = {k: v for k, v in items}",
    "x = {1, 2, 3}",
    "x = {i for i in y}",
    "x = (1,)",
    "x = ()",
    "x = (1, 2, 3)",
    "x = f(1, y=2, *args, **kwargs)",
    "x = f(x for x in y)",
    "x = a.b.c[1:2, 3]",
    "x = a[1:]",
    "x = a[::2]",
    "x = a[:]",
    "x = 'a' 'b'",
    "x = b'ab'",
    "x = 1_000 + 0x1F",
    "x = 1.5e-3",
    "x = 3j",
    "x = ...",
    "x = lambda a, b=1, *args, **kw: a + b",
    "x = (y := 5)",
    "x: int = 5",
    "x: int",
    "x += 1",
    "x <<= 2",
    "x = a | b & c ^ d << 1 >> 2",
    "x = a @ b // c % d",
    "x = ~a",
    "x = a is not b",
    "x = a not in b",
    "x = a in b",
    "x",
    "x = 'it\\'s'",
    "x = 1, 2",
    "x = y = 3",
    "a[0] = 1",
    "a.b = 2",
    "x, y = 1, 2",
    "(x, y) = pair",
    "[x, y] = pair",
    "x = {**a, 'k': 1}",
    "x = f(a)(b)",
    "x = -x",
    "x = 2 ** 2 ** 3",
]


@pytest.mark.parametrize("source", CASES)
def test_expression_matches_oracle(source: str) -> None:
    node = parse_module(source)
    err = parse_err()
    assert err == "", err
    assert N.dump(node) == ast.dump(ast.parse(source))


def test_error_reported_not_raised() -> None:
    node = parse_module("x = 1 +")
    assert node == N.MISSING
    assert parse_err() != ""


@pytest.mark.slow
def test_compile_native_receipt(tmp_path: Path) -> None:
    """The lane receipt: tokenizer, node store and parser inlined into one
    driver compile zero-island, and the binary's parse dump is byte-
    identical to the oracle. Multi-module native compilation is the
    import-closure work item; the inline shape proves the code itself."""
    from tests.test_gates import ENV

    driver = tmp_path / "parsedrive.py"
    gen = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "parser_inline_driver.py"), str(driver), "--parse"],
        capture_output=True,
        text=True,
    )
    assert gen.returncode == 0, gen.stderr
    binary = tmp_path / "parse.bin"
    got = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(driver),
            "--skip-check",
            "--strict",
            "--emit",
            "bin",
            "-o",
            str(binary),
        ],
        cwd=ROOT,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert got.returncode == 0, got.stderr
    probe = tmp_path / "probe.py"
    probe.write_text("x = [i for i in range(3)] + {'a': 1}\n")
    ran = subprocess.run([str(binary), str(probe)], capture_output=True)
    assert ran.returncode == 0
    expected = ast.dump(ast.parse(probe.read_text())) + "\n"
    assert ran.stdout.decode() == expected
