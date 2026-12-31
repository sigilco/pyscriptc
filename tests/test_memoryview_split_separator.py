"""Transient memoryview separators in bytes split calls (issue #2844)."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def _source() -> str:
    return "\n".join(
        [
            "def separator() -> bytes:",
            "    print('sep')",
            "    return b' '",
            "",
            "def maximum() -> int:",
            "    print('cap')",
            "    return 1",
            "",
            "def main() -> int:",
            "    print(repr(b'a b'.split(memoryview(b' '))))",
            "    print(repr(b'a b'.rsplit(memoryview(b' '))))",
            "    print(repr(b'a b c'.split(memoryview(separator()), maximum())))",
            "    print(repr(b'a b c'.rsplit(memoryview(b' '), 1)))",
            "    print(repr(b'a b'.split(sep=memoryview(b' '))))",
            "    return 0",
            "",
        ]
    )


def test_memoryview_split_separator_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "memoryview_split.py", _source())
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_memoryview_mutable_separator_still_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    sep = bytearray(b' ')",
            "    print(repr(b'a b'.split(memoryview(sep))))",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "memoryview_mutable_separator.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode != 0
    assert "memoryview split separators are lowered for immutable bytes sources" in got.stderr
