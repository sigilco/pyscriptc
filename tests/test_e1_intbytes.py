"""E1 item 3: `int(bytes)` parses at runtime.

The builtin table gains one entry: `int` over a single `bytes` value lowers
to `ps_int_from_bytes` (the emitter calls `ps_int_from_buf`), a pure parser in ps_help.c (base 10, CPython's
surrounding-whitespace strip, optional sign, all remaining bytes digits,
i64 range). The other `int()` overloads keep their fence: the no-arg form
stays PS2003, and #501 later added the `int(text, base)` row onto
ps_int_from_base. `int(float)` is pre-existing surface (ps_float_to_int)
and is not touched here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import run_cli, write_case
from tests.test_spike import ROOT

from pyscriptc.lower import lower_source
from pyscriptc.tirserde import dict_to_node


def _entry(mod: dict) -> dict | None:
    return next((fn for fn in mod["functions"] if fn["name"] == mod["entry"]), None)


def test_int_bytes_lower_without_fences() -> None:
    mod = lower_source(
        """
def probe(p: bytes) -> int:
    return int(p) + int(b"-5") + int(b"  42  ")
"""
    )
    assert mod["fences"] == []
    probe = next(fn for fn in mod["functions"] if fn["name"] == "probe")
    ret = dict_to_node(probe["body"][0])
    assert ret.kind == "return"
    calls: list[object] = []

    def walk(expr: object) -> None:
        node = dict_to_node(expr)
        if getattr(node, "symbol", "") == "ps_int_from_bytes":
            calls.append(node)
            return
        for child in (node.left, node.right, node.value):
            if child is not None:
                walk(child)

    walk(ret.value)
    assert len(calls) == 3
    for call in calls:
        callee = dict_to_node(call.callee)
        assert callee.kind == "module" and callee.module == "builtins" and callee.name == "int"
        assert call.type.kind == "int"
        assert call.args[0].type.kind == "bytes"


def test_int_bytes_value_and_entry_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "parse.py",
        "\n".join(
            [
                "def probe(p: bytes) -> int:",
                "    return int(p)",
                "",
                "",
                "print(int(b'123'))",
                "print(probe(b'-5'))",
                "print(probe(b'  42  '))",
                "print(int(b'007'))",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "parse"))
    assert got.returncode == 0, got.stderr
    expect = "123\n-5\n42\n7\n"
    assert got.stdout == expect == _oracle(path)


def _oracle(path: Path) -> str:
    proc = subprocess.run([sys.executable, str(path)], cwd=ROOT, capture_output=True, text=True, check=True)
    return proc.stdout


def test_int_bytes_whitespace_and_sign_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "ws.py",
        "\n".join(
            [
                "def probe(p: bytes) -> int:",
                "    return int(p)",
                "",
                "",
                "print(probe(b'\\t\\n 5 \\r\\n'))",
                "print(probe(b'+7'))",
                "print(probe(b'9223372036854775807'))",
                "print(probe(b'-9223372036854775808'))",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "ws"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(path)


def test_int_bytes_invalid_literal_raises_value_error(tmp_path: Path) -> None:
    # 'b'1_0'' is not here: CPython's digit separator parses it (see
    # test_int_bytes_underscore_separator_matches_cpython).
    for literal in ("b'1x'", "b''", "b'  '", "b'- 1'", "b'_1'", "b'1_'", "b'1__0'"):
        path = write_case(tmp_path, "bad.py", f"print(int({literal}))\n")
        got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "bad"))
        assert got.returncode != 0, literal
        assert "ValueError" in got.stderr, literal


def test_int_bytes_invalid_literal_message_carries_the_repr(tmp_path: Path) -> None:
    # CPython 3.14 appends the repr'd literal: bytes quote as b'1x'
    # (issue #1424), str quotes as 'x'. The message is the runtime's own
    # repr, quotes and escapes included.
    path = write_case(
        tmp_path,
        "msg.py",
        "\n".join(["def probe(p: bytes) -> int:", "    return int(p)", "", "", "print(int(b'1x'))", ""]),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "msg"))
    assert got.returncode != 0, got.stdout
    assert "ValueError: invalid literal for int() with base 10: b'1x'" in got.stderr, got.stderr


def test_int_bytes_unicode_whitespace_matches_cpython(tmp_path: Path) -> None:
    # CPython strips Unicode spaces (U+00A0, U+2000..U+200A, U+3000, ...)
    # around the literal but keeps the file separators U+001C..U+001F as
    # literal bytes; both sides here carry their own file's bytes so the
    # oracle diff stays byte-true.
    sources = [
        "print(int('\u00a0-3\u00a0'))",
        "print(int('\u2003-3\u200a'))",
        "print(int('\u3000-3'))",
        "print(int('\u2028-3'))",
        "print(int(' -3 '))",
    ]
    for index, body in enumerate(sources):
        path = write_case(tmp_path, f"uni{index}.py", f"{body}\n")
        got = run_cli(
            "compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / f"uni{index}")
        )
        assert got.returncode == 0, got.stderr
        assert got.stdout == _oracle(path), body


def test_int_bytes_out_of_i64_range_stays_a_runtime_error(tmp_path: Path) -> None:
    # CPython has bignums, so the value itself never errors there; the i64
    # subset fences at runtime with ValueError instead, like json integers.
    path = write_case(tmp_path, "big.py", "print(int(b'9223372036854775808'))\n")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "big"))
    assert got.returncode != 0
    assert "ValueError" in got.stderr


def test_int_bytes_underscore_separator_matches_cpython(tmp_path: Path) -> None:
    # CPython's digit separator: '1_0' parses, '_1', '1_', '1__0' and '1_x'
    # raise; the base-10 form has the same rule the base form has.
    sources = [
        "print(int('1_0'))",
        "print(int('1_0_1'))",
        "print(int('12_34'))",
        "print(int(b'1_0'))",
        "print(int('-1_0'))",
        "print(int(' 1_0 ', 10))",
    ]
    for index, body in enumerate(sources):
        path = write_case(tmp_path, f"us{index}.py", f"{body}\n")
        got = run_cli(
            "compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / f"us{index}")
        )
        assert got.returncode == 0, got.stderr
        assert got.stdout == _oracle(path), body
    for bad in ("'_1'", "'1_'", "'1__0'", "'1_x'", "b'_1'", "b'1_'"):
        path = write_case(tmp_path, "badus.py", f"print(int({bad}))\n")
        got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "badus"))
        assert got.returncode != 0, bad
        assert "ValueError" in got.stderr, bad


def test_int_base_zero_lowers_without_fences() -> None:
    mod = lower_source(
        """
def probe(text: str) -> int:
    return int(text, 0) + int(text, base=0)
"""
    )
    assert mod["fences"] == []


def test_int_base_zero_inference_and_errors_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "base_zero.py",
        "\n".join(
            [
                "cases: list[str] = [",
                '    "0", "00", "0_0", "1_0", "0x10", "0X_10", "0o17", "0O10", "0b101", "0B10",',
                '    "+0x10", "-0o10", "+0B_101", "-0Xf", " 0x10 ", "000", "00_0", "0_00",',
                '    "0b_1", "0o_7", "0b1_0", "0o1_0", "010", "01", "0001", "0_1", "00_1",',
                '    "0__0", "00x1", "0_0x1", "000x1", "0x", "0x_", "0xg", "0b2", "_10", "10_",',
                "]",
                "for text in cases:",
                "    try:",
                "        print(repr(text), int(text, 0))",
                "    except ValueError as e:",
                "        print(repr(text), 'err', str(e))",
                "print('keyword', int('0o17', base=0), int('0b11', base=0))",
                "print('bytes', int(b'0x10', 0), int(b'0o17', base=0))",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "base_zero"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(path)


def test_int_base_unicode_decimal_digits_match_cpython(tmp_path: Path) -> None:
    # Unicode Nd digits carry their decimal value in explicit-base str input,
    # including after a sign or separator and after a base prefix. Bytes input
    # remains byte-oriented, so the same UTF-8 spellings stay invalid there.
    lines = [
        "print(int('١٢٣', 10))",
        "print(int('١٢٣', 16))",
        "print(int('+١_٢', 10))",
        "print(int(' ١٢ ', 10))",
        "print(int('0x١', 16))",
        "print(int('0b١', 2))",
        "print(int('०١٢३४५६७८९', 10))",
        "print(int('١٢٣', 0))",
        "print(int('+١_٢', 0))",
        "print(int('0x١', 0))",
        "print(int('0b١', 0))",
        "print(int(b'123', 10))",
        "print(int(b'\\t123\\r\\n', 10))",
    ]
    path = write_case(tmp_path, "unicodebase.py", "\n".join(lines) + "\n")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "unicodebase"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(path)
    for body in (
        "print(int('٢', 2))",
        "print(int('١_', 10))",
        "print(int('0١', 0))",
        "print(int('0_١', 0))",
        "print(int(b'\\xd9\\xa1', 10))",
    ):
        path = write_case(tmp_path, "unicodebasebad.py", body + "\n")
        got = run_cli(
            "compile",
            str(path),
            "--run",
            "--emit",
            "bin",
            "--call",
            "main",
            "-o",
            str(tmp_path / "unicodebasebad"),
        )
        assert got.returncode != 0, body
        assert "ValueError" in got.stderr, body
    error_lines = [
        "for value in (b'\\xd9\\xa1', b'\\xc2\\xa0123', b'1x'):",
        "    try:",
        "        int(value, 10)",
        "        print('miss')",
        "    except ValueError as e:",
        "        print(str(e))",
    ]
    path = write_case(tmp_path, "unicodebasebytesmsg.py", "\n".join(error_lines) + "\n")
    got = run_cli(
        "compile",
        str(path),
        "--run",
        "--emit",
        "bin",
        "--call",
        "main",
        "-o",
        str(tmp_path / "unicodebasebytesmsg"),
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(path)


def test_int_other_overloads_keep_fencing() -> None:
    # int(float) is not part of this item: it was already lowered on master
    # (ps_float_to_int) and stays as-is. The base row takes str or bytes: a
    # non-text base call fences naming it.
    for source in ("int(2.5, 10)\n", 'int("ff", base=16, radix=8)\n'):
        mod = lower_source(source)
        assert [f["code"] for f in mod["fences"]] == ["PS2003"], source
