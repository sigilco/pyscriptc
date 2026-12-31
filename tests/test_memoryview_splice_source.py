"""Transient memoryview bytearray splice sources (issue #2853)."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def _source() -> str:
    return "\n".join(
        [
            "def source() -> bytes:",
            "    print('source')",
            "    return b'xy'",
            "",
            "def lower() -> int:",
            "    print('lower')",
            "    return 0",
            "",
            "def upper() -> int:",
            "    print('upper')",
            "    return 2",
            "",
            "def main() -> int:",
            "    first = bytearray(b'abcdef')",
            "    alias = first",
            "    first[:2] = memoryview(b'xy')",
            "    print(len(alias), alias[0], alias[1], alias[2])",
            "    second = bytearray(b'abcdef')",
            "    second[lower():upper()] = memoryview(source())",
            "    print(len(second), second[0], second[1], second[2])",
            "    empty = bytearray(b'a')",
            "    empty[:] = memoryview(b'')",
            "    print(len(empty))",
            "    return 0",
            "",
        ]
    )


def test_memoryview_splice_source_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "memoryview_splice.py", _source())
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_memoryview_mutable_splice_source_still_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    source = bytearray(b'xy')",
            "    receiver = bytearray(b'ab')",
            "    receiver[:] = memoryview(source)",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "memoryview_mutable_splice.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode != 0
    assert "memoryview splice sources are lowered for immutable bytes sources" in got.stderr
