"""Unit pins for the CPython corpus extraction harness (#2326)."""

from pathlib import Path

from scripts.cpython_corpus_extract import extract


def _extract(tmp_path: Path, body: str) -> str:
    source = tmp_path / "test_shape.py"
    source.write_text(
        f"import unittest\n\n\nclass ShapeTest(unittest.TestCase):\n    def test_shape(self):\n{body}\n",
        encoding="utf-8",
    )
    probes = extract(source)
    assert len(probes) == 1
    return probes[0][1]


def test_extraction_adds_compile_scaffolding_annotations(tmp_path: Path) -> None:
    src = _extract(
        tmp_path,
        "        def check(n):\n            l = [0] * n\n            print(repr(l))\n        check(10)",
    )
    assert "def check(n: int) -> None:" in src
    assert "l: list[int] = [0] * n" in src


def test_extraction_annotates_an_empty_container_assignment(tmp_path: Path) -> None:
    src = _extract(
        tmp_path,
        "        x = []\n        x[:] = x\n        print(repr(x))",
    )
    assert "x: list[int] = []" in src


def test_extraction_refines_an_empty_dict_from_subscript_writes(tmp_path: Path) -> None:
    src = _extract(
        tmp_path,
        "        d = {}\n        d[1] = 1\n        print(repr(d))",
    )
    assert "d: dict[int, int] = {}" in src


def test_extraction_refines_an_empty_list_from_append_writes(tmp_path: Path) -> None:
    src = _extract(
        tmp_path,
        "        x = []\n        x.append('a')\n        print(repr(x))",
    )
    assert "x: list[str] = []" in src


def test_extraction_keeps_try_finally_without_an_else_clause(tmp_path: Path) -> None:
    src = _extract(
        tmp_path,
        "        try:\n            pass\n        finally:\n            pass",
    )
    assert "    else:" not in src
    compile(src, "<probe>", "exec")


def test_extraction_does_not_annotate_a_function_whose_annotations_are_observed(tmp_path: Path) -> None:
    src = _extract(
        tmp_path,
        "        def check(n):\n"
        "            print(repr(n))\n"
        "        check(10)\n"
        "        print(repr(check.__annotations__))",
    )
    assert "def check(n):" in src
