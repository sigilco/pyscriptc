"""E1 item C20: `sorted(seq, key=lambda w: expr)` is a narrow decorate slice.

This is not the callables epic. The lambda must be one positional parameter
and a plain scalar-or-tuple body; the lowering builds one key list per key
field in a synthesized extraction loop, stable-sorts an index list by those
keys, and rebuilds the element list through the permutation. Every other
`key=` shape keeps a precise fence, as does a non-literal `reverse=`.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

from pyscriptc._irnode import F_TOPT
from pyscriptc.lower import lower_source
from pyscriptc.tirserde import dict_to_type


def _entry(mod: dict) -> dict | None:
    return next((fn for fn in mod["functions"] if fn["name"] == mod["entry"]), None)


def _names(stmts: list[dict]) -> set[str]:
    found: set[str] = set()

    def walk(body: list[dict]) -> None:
        for stmt in body:
            if stmt.get("target"):
                found.add(stmt["target"])
            for key in ("body", "then", "else"):
                if isinstance(stmt.get(key), list):
                    walk(stmt[key])

    walk(stmts)
    return found


def test_sorted_key_lambda_sorts_by_field() -> None:
    mod = lower_source(
        """
def probe(xs: list[str]) -> list[str]:
    return sorted(xs, key=lambda w: w)
"""
    )
    assert mod["fences"] == []
    entry = _entry(mod)
    assert entry is not None
    names = _names(entry["body"])
    # One key list for the one field, plus the element and index lists.
    assert any("k0" in name for name in names)
    assert any("idx" in name for name in names)


def test_sorted_key_over_dict_iterates_keys() -> None:
    mod = lower_source(
        """
def probe(d: dict[str, int]) -> list[str]:
    return sorted(d, key=lambda w: (-d[w], w))
"""
    )
    assert mod["fences"] == []
    entry = _entry(mod)
    assert entry is not None
    names = _names(entry["body"])
    assert any("k0" in name for name in names)
    assert any("k1" in name for name in names)


def test_sorted_key_callable_value_lowers() -> None:
    """A key held in a variable (issue #1755) calls through the cell."""
    mod = lower_source(
        """
def f(w: str) -> str:
    return w

def probe(xs: list[str]) -> list[str]:
    return sorted(xs, key=f)
"""
    )
    assert mod["fences"] == []
    probe = next(fn for fn in mod["functions"] if fn["name"] == "probe")
    names = _names(probe["body"])
    # One pinned keyfn plus the single key array the extraction loop fills.
    assert any("keyfn" in name for name in names)
    assert any("k0" in name for name in names)


def test_sorted_key_rejects_non_callable_value() -> None:
    mod = lower_source(
        """
def probe(xs: list[str]) -> list[str]:
    bad: int = 3
    return sorted(xs, key=bad)
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"
    assert "single-argument callable" in mod["fences"][0]["message"]


def test_sorted_key_rejects_tuple_returning_callable() -> None:
    mod = lower_source(
        """
def pair(w: str) -> tuple[str, int]:
    return (w, len(w))

def probe(xs: list[str]) -> list[str]:
    return sorted(xs, key=pair)
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"
    assert "returns a scalar" in mod["fences"][0]["message"]


def test_sorted_key_rejects_multi_param_lambda() -> None:
    mod = lower_source(
        """
def probe(xs: list[str]) -> list[str]:
    return sorted(xs, key=lambda a, b: a)
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"
    assert "one positional parameter" in mod["fences"][0]["message"]


def test_sorted_key_rejects_lambda_inside_key() -> None:
    mod = lower_source(
        """
def probe(xs: list[str]) -> list[str]:
    return sorted(xs, key=lambda w: (lambda q: q)(w))
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"
    assert "a sorted key= lambda is a plain expression" in mod["fences"][0]["message"]


def test_sorted_reverse_keyword_lowers() -> None:
    mod = lower_source(
        """
def probe(xs: list[int]) -> list[int]:
    return sorted(xs, reverse=True)
"""
    )
    assert mod["fences"] == []


def test_sorted_reverse_nonliteral_still_fences() -> None:
    mod = lower_source(
        """
def probe(xs: list[int], flip: bool) -> list[int]:
    return sorted(xs, reverse=flip)
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"


def test_dict_get_two_args_lowers() -> None:
    mod = lower_source(
        """
def probe(d: dict[str, int], w: str) -> int:
    return d.get(w, 0)
"""
    )
    assert mod["fences"] == []


def test_dict_get_one_arg_lowers_optional() -> None:
    # R26: the 1-arg form now has an IR type — `val | None` as a tagged cell.
    mod = lower_source(
        """
def probe(d: dict[str, int], w: str) -> int | None:
    return d.get(w)
"""
    )
    assert mod["fences"] == []
    probe = next(fn for fn in mod["functions"] if fn["name"] == "probe")
    ret = dict_to_type(probe["returnType"])
    assert ret.flags & F_TOPT
    assert ret.elem.kind == "int"


def test_sorted_key_values_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sortedkey_vals.py",
        "\n".join(
            [
                "def probe() -> str:",
                '    words: list[str] = ["fig", "apple", "kiwi", "banana", "plum"]',
                "    a: list[str] = sorted(words, key=lambda w: w)",
                "    b: list[str] = sorted(words, key=lambda w: len(w))",
                "    c: list[str] = sorted(words, key=lambda w: (-len(w), w))",
                '    return a[0] + a[1] + a[4] + "|" + b[0] + b[1] + "|" + c[0] + c[1]',
                "",
            ]
        ),
    )
    out = str(tmp_path / "sortedkey_vals")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_sorted_key_is_stable(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sortedkey_stable.py",
        "\n".join(
            [
                "def probe() -> int:",
                '    words: list[str] = ["bb", "aa", "c", "dd", "a", "b"]',
                "    got: list[str] = sorted(words, key=lambda w: len(w))",
                '    want: list[str] = ["c", "a", "b", "bb", "aa", "dd"]',
                "    i: int = 0",
                "    same: int = 1",
                "    while i < len(got):",
                "        if got[i] != want[i]:",
                "            same = 0",
                "        i = i + 1",
                "    return same",
                "",
            ]
        ),
    )
    out = str(tmp_path / "sortedkey_stable")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "1"


def test_sorted_key_over_dict_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sortedkey_dict.py",
        "\n".join(
            [
                "def probe() -> int:",
                "    counts: dict[str, int] = {}",
                '    for w in "b a c a b a".split():',
                "        counts[w] = counts.get(w, 0) + 1",
                "    keys: list[str] = sorted(counts, key=lambda w: (-counts[w], w))",
                "    total: int = 0",
                "    i: int = 0",
                "    while i < len(keys):",
                "        total = total * 10 + counts[keys[i]]",
                "        i = i + 1",
                "    return total",
                "",
            ]
        ),
    )
    out = str(tmp_path / "sortedkey_dict")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    assert got.stdout.strip() == "321"


def test_word_freq_output_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "word_freq_like.py",
        "\n".join(
            [
                'text = "the quick brown fox jumps over the lazy dog'
                ' the fox barks and the dog runs away from the quick fox"',
                "counts: dict[str, int] = {}",
                "for word in text.split():",
                "    counts[word] = counts.get(word, 0) + 1",
                "for word in sorted(counts, key=lambda w: (-counts[w], w)):",
                "    print(word, counts[word])",
                "",
            ]
        ),
    )
    out = str(tmp_path / "word_freq_like")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", out)
    assert got.returncode == 0, got.stderr
    # The program is a script, so the oracle is the interpreter on the file.
    want = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True)
    assert got.stdout == want.stdout


if __name__ == "__main__":
    sys.exit(0)


def test_sorted_of_set_types_the_list() -> None:
    """Issue #1621: sorted of a set is the list of its elements, not the set."""
    mod = lower_source(
        """
def probe(xs: set[int]) -> list[int]:
    return sorted(xs)
"""
    )
    assert mod["fences"] == []
    entry = _entry(mod)
    assert entry is not None
    ret = entry["returnType"]
    assert ret["kind"] == "list" and not ret.get("set")


def test_sorted_of_set_with_key_compiles() -> None:
    mod = lower_source(
        """
def probe(xs: set[str]) -> list[str]:
    return sorted(xs, key=lambda w: len(w))
"""
    )
    assert mod["fences"] == []


def test_sorted_key_len_builtin_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "sklen.py",
        """
def f() -> int:
    xs: list[str] = ["ccc", "a", "bb"]
    for y in sorted(xs, key=len):
        print(y)
    return 0
""",
    )
    got = compile_run(tmp_path, path, "f")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f")


def test_sorted_key_callable_value_byte_matches(tmp_path: Path) -> None:
    """The query-builder shape: the key crosses a function boundary (issue #1755)."""
    path = write_case(
        tmp_path,
        "sortedkey_callable.py",
        "\n".join(
            [
                "from collections.abc import Callable",
                "",
                "",
                "def order(rows: list[str], keyfn: Callable[[str], str]) -> list[str]:",
                "    return sorted(rows, key=keyfn)",
                "",
                "",
                "def probe() -> str:",
                "    def first(s: str) -> str:",
                "        return s[0]",
                '    words: list[str] = ["bb", "aa", "dd", "cc", "ab", "ba"]',
                "    a: list[str] = sorted(words, key=first)",
                "    b: list[str] = order(words, first)",
                "    c: list[str] = sorted(words, key=first, reverse=True)",
                "    def second(s: str) -> str:",
                "        return s[1]",
                "    keyfn: Callable[[str], str] = second",
                "    d: list[str] = sorted(words, key=keyfn)",
                '    return a[0] + a[5] + "|" + b[0] + "|" + c[0] + "|" + d[0] + d[1]',
                "",
            ]
        ),
    )
    out = str(tmp_path / "sortedkey_callable")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_sorted_key_tuple_elements_byte_identical(tmp_path: Path) -> None:
    # The element type is free under a key: comparisons read the key columns,
    # the permutation only copies elements. Tuple elements - the shape the
    # scalar-element gate fenced - sort byte-identically, stable and reverse.
    source = """\
def probe() -> int:
    rows = [("b", 2), ("a", 1), ("c", 2), ("d", 1)]
    out = sorted(rows, key=lambda r: r[1])
    for r in out:
        print(r[0], r[1])
    print("--")
    out2 = sorted(rows, key=lambda r: r[1], reverse=True)
    for r in out2:
        print(r[0], r[1])
    print("--")
    best = max(rows, key=lambda r: r[1])
    worst = min(rows, key=lambda r: r[1])
    print(best[0], worst[0])
    return 0
"""
    path = write_case(tmp_path, "sortup.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    # stability: equal keys keep original order in both directions
    lines = got.stdout.splitlines()
    assert lines[:4] == ["a 1", "d 1", "b 2", "c 2"]
    assert lines[5:9] == ["b 2", "c 2", "a 1", "d 1"]


def test_sorted_key_class_instances_byte_identical(tmp_path: Path) -> None:
    source = """\
from dataclasses import dataclass


@dataclass
class Item:
    name: str
    score: int


def probe() -> int:
    items = [Item("x", 5), Item("y", 3), Item("z", 5)]
    res = sorted(items, key=lambda it: it.score)
    for it in res:
        print(it.name, it.score)
    print(res[0] is items[1])
    best = max(items, key=lambda it: it.score)
    print(best.name)
    return 0
"""
    path = write_case(tmp_path, "sortcls.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_list_sort_key_in_place_byte_identical(tmp_path: Path) -> None:
    # `xs.sort(key=...)` mutates the receiver: an alias observes the ordering,
    # exactly CPython's in-place contract.
    source = """\
def probe() -> int:
    rows = [("b", 2), ("a", 1), ("c", 2), ("d", 1)]
    alias = rows
    rows.sort(key=lambda r: r[1])
    for r in alias:
        print(r[0], r[1])
    print("--")
    rows.sort(key=lambda r: r[1], reverse=True)
    for r in rows:
        print(r[0], r[1])
    print("--")
    words = ["aaa", "b", "cc"]
    words.sort(key=len)
    print(words[0], words[2])
    return 0
"""
    path = write_case(tmp_path, "insort.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")
    lines = got.stdout.splitlines()
    assert lines[:4] == ["a 1", "d 1", "b 2", "c 2"]
