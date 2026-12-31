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

from tests.test_gates import compile_run, run_cli, write_case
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


def test_int_other_overloads_keep_fencing() -> None:
    # The no-arg form fences. int(float) is not part of this item: it was
    # already lowered on master (ps_float_to_int) and stays as-is. The
    # base row takes str or bytes: a non-text base call fences naming it.
    mod = lower_source("int()\n")
    assert len(mod["fences"]) == 1
    fence = mod["fences"][0]
    assert fence["code"] == "PS2003"
    assert "int is not lowered for these arguments" in fence["message"]
    for source in ("int(2.5, 10)\n", 'int("ff", base=16, radix=8)\n'):
        mod = lower_source(source)
        assert [f["code"] for f in mod["fences"]] == ["PS2003"], source


def test_int_memoryview_bytes_matches_cpython(tmp_path: Path) -> None:
    # The chained immutable-memoryview form erases the transient view object;
    # the source still evaluates exactly once before the byte-input parse.
    source = "\n".join(
        [
            "def source() -> bytes:",
            "    print('source')",
            "    return b'  +1_234\\t'",
            "",
            "def main() -> None:",
            "    print(int(memoryview(b'12')))",
            "    print(int(memoryview(source())))",
            "    print(int(memoryview(b' -5 ')))",
            "",
        ]
    )
    path = write_case(tmp_path, "int_memoryview.py", source)
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    oracle = subprocess.run(
        [sys.executable, "-c", source + "\nmain()\n"], capture_output=True, text=True, check=True
    ).stdout
    assert got.stdout == oracle


def test_int_memoryview_invalid_and_empty_match_bytes_literals(tmp_path: Path) -> None:
    for literal in ("b'1x'", "b''"):
        path = write_case(tmp_path, "badmv.py", f"print(int(memoryview({literal})))\n")
        got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "badmv"))
        assert got.returncode != 0, literal
        assert f"ValueError: invalid literal for int() with base 10: {literal}" in got.stderr, got.stderr


def test_int_memoryview_mutable_source_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> None:",
            "    source = bytearray(b'12')",
            "    print(int(memoryview(source)))",
            "",
        ]
    )
    path = write_case(tmp_path, "int_memoryview_mutable.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode != 0
    assert "memoryview int conversions are lowered for immutable bytes sources" in got.stderr
