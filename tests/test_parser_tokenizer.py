# SPDX-License-Identifier: Apache-2.0
"""The differential harness of the native parser lane (#2366).

Two instruments of parity, per the lane architecture: the tokenizer output
is compared byte-for-byte against CPython's own `tokenize` oracle over the
repo corpus, and the compile-native receipt proves the same source compiles
to a zero-island binary whose output is again byte-identical.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.parser.oracle import diff_oracle, oracle_dump

ROOT = Path(__file__).resolve().parents[1]

PROBE_CASES = [
    "x = 1\n",
    "x = (1 +\n\n# comment\n     2)\n",
    "x = 1 \\\n + 2\n",
    "# only a comment\n",
    "x = 1 # trailing\n",
    "def f():\n    pass\n",
    "if x:\n    a()\n    b()\nc()\n",
    "s = '''ab\ncd'''\n",
    "",
    "\n\n",
    "x=1",
    "if x:\n\tpass\n",
    "x = ('''a\nb''' + 1)\n",
    "s = 'it\\'s'\n",
    'b"bytes"\n',
    "0x1F 0o17 0b101 1_000 1.5e-3j .5 1.\n",
    'f"a{x}b"\n',
    'f"{x!r:>10}"\n',
    'f"{x=}"\n',
    'f"{{}}"\n',
    'f"{d[1]}"\n',
    'f"{f"{x}"}"\n',
    'f"{x:{w}.{p}}"\n',
    "f'''{a}\nmulti'''\n",
    'f"{sig}) {{{entry}}}"\n',
]


@pytest.mark.parametrize("source", PROBE_CASES)
def test_probe_case_matches_the_oracle(source: str) -> None:
    assert diff_oracle(source) == ""


def _corpus_files() -> list[Path]:
    return sorted((ROOT / "src" / "pyscriptc").rglob("*.py"))


def test_compiler_source_tree_is_byte_exact() -> None:
    """The self-referential corpus: every compiler source file tokenizes
    byte-identically to the CPython oracle - kind, text, and both coordinate
    pairs per token."""
    divergences: list[str] = []
    for path in _corpus_files():
        diff = diff_oracle(path.read_text(encoding="utf-8"))
        if diff:
            divergences.append(str(path.relative_to(ROOT)))
    assert divergences == []


def test_unicode_line_boundaries_are_string_content() -> None:
    """str.splitlines breaks on \\x85/\\u2028; the Python tokenizer must not."""
    source = 's = "a\x85b\u2028c"\n'
    assert diff_oracle(source) == ""


def test_dedent_lands_on_the_content_column() -> None:
    source = "try:\n    x()\nexcept E:\n    y()\n"
    assert diff_oracle(source) == ""


@pytest.mark.slow
def test_compile_native_receipt(tmp_path: Path) -> None:
    """The lane receipt: the parser modules inlined into one driver compile
    to a zero-island binary whose token dumps are byte-identical to the
    oracle over real source files. Multi-module native compilation is the
    import-closure work item; the inline shape proves the code itself."""
    from tests.test_gates import ENV

    driver = tmp_path / "tokdrive.py"
    gen = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "parser_inline_driver.py"), str(driver)],
        capture_output=True,
        text=True,
    )
    assert gen.returncode == 0, gen.stderr
    binary = tmp_path / "tok.bin"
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
    probes = sorted((ROOT / "src" / "pyscriptc" / "parser").rglob("*.py"))
    assert probes
    for probe in probes:
        ran = subprocess.run([str(binary), str(probe)], capture_output=True)
        assert ran.returncode == 0
        expected = oracle_dump(probe.read_text(encoding="utf-8"))
        assert ran.stdout.decode() == expected, probe
