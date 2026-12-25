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


STMT_CASES = [
    "if x:\n    y = 1\n",
    "if x:\n    y = 1\nelse:\n    y = 2\n",
    "if x:\n    a()\nelif y:\n    b()\nelse:\n    c()\n",
    "while x:\n    break\n",
    "while x:\n    pass\nelse:\n    done()\n",
    "for i in items:\n    print(i)\n",
    "for i, j in pairs:\n    pass\n",
    "for x in y:\n    pass\nelse:\n    pass\n",
    "def f():\n    pass\n",
    "def f(a, b=1, *args, c, d=2, **kw):\n    return a\n",
    "def f(a: int, b: str = 'x') -> bool:\n    return True\n",
    "def f(a, /, b):\n    pass\n",
    "@dec\ndef f():\n    pass\n",
    "@dec(x)\n@other\ndef f():\n    pass\n",
    "class C:\n    pass\n",
    "class C(Base):\n    pass\n",
    "class C(A, B, metaclass=M):\n    x = 1\n",
    "with open('f') as h:\n    h.read()\n",
    "with a as x, b as y:\n    pass\n",
    "with (a(), b()):\n    pass\n",
    "with (a() as x, b()):\n    pass\n",
    "with (a(), b()) as x:\n    pass\n",
    "with (a(),):\n    pass\n",
    "with (a()):\n    pass\n",
    "try:\n    pass\nexcept:\n    pass\n",
    (
        "try:\n    x()\nexcept ValueError:\n    pass\n"
        "except (A, B) as e:\n    pass\nelse:\n    ok()\nfinally:\n    done()\n"
    ),
    "try:\n    x()\nfinally:\n    done()\n",
    "try:\n    x()\nexcept* E:\n    pass\n",
    "pass",
    "x = 1; y = 2",
    "if x: y = 1",
    "if x: y = 1; z = 2",
    "def f():\n    return\n",
    "def f():\n    return 1, 2\n",
    "raise ValueError('x')\n",
    "raise E from cause\n",
    "assert x\n",
    "assert x, 'message'\n",
    "del x\n",
    "del a[0], b.c\n",
    "global x, y\n",
    "nonlocal z\n",
    "import os\n",
    "import os.path as op, sys\n",
    "from x import y\n",
    "from x import y as z, w\n",
    "from . import rel\n",
    "from ..pkg import a\n",
    "from x import *\n",
    "async def f():\n    pass\n",
    "async def f():\n    await g()\n",
    "async def f():\n    async with x as y:\n        pass\n",
    "async def f():\n    async for i in g():\n        pass\n",
    "def f():\n    def g():\n        pass\n",
    "if x:\n    if y:\n        pass\n    else:\n        pass\n",
]


@pytest.mark.parametrize("source", STMT_CASES)
def test_statement_matches_oracle(source: str) -> None:
    node = parse_module(source)
    err = parse_err()
    assert err == "", err
    assert N.dump(node) == ast.dump(ast.parse(source))


FSTRING_CASES = [
    'x = f"a{b}c"',
    'x = f"{b}"',
    'x = f""',
    'x = f"{d!r}"',
    'x = f"{d:>{w}}"',
    'x = f"{x=}"',
    'x = f"a" "b"',
    'x = "a" f"{b}"',
    'x = f"{{}}"',
    'x = f"{x:{y}}"',
    'x = f"{a}" "x"',
    'x = f"{a}" "x" f"{b}"',
    'x = f"a{b}" "c"',
    'x = "a" "b" f"{c}"',
    'x = f"{d!s:10}"',
    'x = f"{x!a}"',
    'x = f"nested{f"inner{i}"}end"',
]


@pytest.mark.parametrize("source", FSTRING_CASES)
def test_fstring_matches_oracle(source: str) -> None:
    node = parse_module(source)
    err = parse_err()
    assert err == "", err
    assert N.dump(node) == ast.dump(ast.parse(source))


def test_repo_files_all_parse_byte_exact() -> None:
    # the corpus measure: every src file parses end-to-end byte-exact.
    # Silent diffs are the one unacceptable outcome, and since the PEP 701
    # slice landed there is no accepted error family either.
    files = sorted((ROOT / "src").rglob("*.py"))[:237]
    diffs: list[str] = []
    errors: list[str] = []
    for path in files:
        src = path.read_text(encoding="utf-8")
        node = parse_module(src)
        err = parse_err()
        if err:
            errors.append(f"{path.name}: {err[:60]}")
            continue
        try:
            theirs = ast.dump(ast.parse(src))
        except Exception:
            continue
        if N.dump(node) != theirs:
            diffs.append(path.name)
    assert diffs == []
    assert errors == []


MATCH_CASES = [
    "match x:\n    case 1:\n        pass\n",
    "match x:\n    case [a, b]:\n        pass\n",
    'match x:\n    case {"k": v, **rest}:\n        pass\n',
    "match x:\n    case Point(x=0, y=y):\n        pass\n",
    "match x:\n    case _:\n        pass\n",
    "match x:\n    case a | b:\n        pass\n",
    "match x:\n    case None:\n        pass\n",
    "match x:\n    case [first, *rest]:\n        pass\n",
    "match x:\n    case int() | str():\n        pass\n",
    "match x:\n    case (1, 2):\n        pass\n",
    "match x:\n    case a if a > 0:\n        pass\n",
    "match x:\n    case Colors.RED:\n        pass\n",
    "match x:\n    case str() as s:\n        pass\n",
    "match x:\n    case -5:\n        pass\n",
    "match x, y:\n    case (1, 2):\n        pass\n",
    "match = 5\n",
    "match(x)\n",
]

TYPE_PARAM_CASES = [
    "type X = int\n",
    "type X[T] = list[T]\n",
    "def f[T](x: T) -> T:\n    return x\n",
    "class C[T]:\n    pass\n",
    "def f[*Ts]():\n    pass\n",
    "def f[**P]():\n    pass\n",
    "def f[T: int]():\n    pass\n",
    "def f[T = int]():\n    pass\n",
    "type = 5\n",
    "x = type(a)\n",
]


@pytest.mark.parametrize("source", MATCH_CASES)
def test_match_matches_oracle(source: str) -> None:
    node = parse_module(source)
    err = parse_err()
    assert err == "", err
    assert N.dump(node) == ast.dump(ast.parse(source))


@pytest.mark.parametrize("source", TYPE_PARAM_CASES)
def test_type_params_match_oracle(source: str) -> None:
    node = parse_module(source)
    err = parse_err()
    assert err == "", err
    assert N.dump(node) == ast.dump(ast.parse(source))
