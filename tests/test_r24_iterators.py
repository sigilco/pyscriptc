"""R24 iterator protocol: iter/next builtins, map/filter/reversed as values,
range/enumerate/zip as stored values, and generator expressions.

Model: iterator values are cursor records ``{seq: list[T], idx: int}`` —
the sequence materializes eagerly (lists stay lists; dicts materialize their
keys; str/bytes/file iterators materialize into lists first), and ``next`` /
``for`` / ``list`` advance or drain the cursor. Generator expressions are the
same eager model: ``(x*2 for x in xs)`` materializes into a list at definition.

Each oracle test compiles a probe and diffs its stdout against CPython.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import oracle, run_cli, write_case


def _oracle_diff(tmp_path: Path, name: str, source: str, func: str = "probe") -> None:
    path = write_case(tmp_path, name, source)
    out = str(tmp_path / name.removesuffix(".py"))
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", func, "-o", out)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, func)


def test_iter_next_and_default(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_iternext.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [10, 20, 30]",
                "    it: Iterator[int] = iter(xs)",
                "    a: int = next(it)",
                "    b: int = next(it)",
                "    c: int = next(it)",
                "    d: int = next(it, 99)",
                "    e: int = next(it, 7)",
                "    return a + b * 10 + c * 100 + d * 1000 + e * 10000",
                "",
            ]
        ),
    )


def test_for_loop_consumes_iterator(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_fordrain.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1, 2, 3, 4]",
                "    it: Iterator[int] = iter(xs)",
                "    total: int = 0",
                "    for x in it:",
                "        total += x",
                "    for x in it:",
                "        total += 100",
                "    return total + next(it, 0)",
                "",
            ]
        ),
    )


def test_bytearray_iter_next_and_live_mutation(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_baiter.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    ba = bytearray([97, 98, 99])",
                "    it: Iterator[int] = iter(ba)",
                "    print(next(it))",
                "    ba.clear()",
                "    print(list(it))",
                "    print(next(it, 7))",
                "    bb = bytearray([1, 2, 3])",
                "    live: Iterator[int] = iter(bb)",
                "    print(next(live))",
                "    bb.append(4)",
                "    print(list(live))",
                "    return 0",
                "",
            ]
        ),
    )


def test_for_over_bytearray_and_iterator_drains(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_bafor.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    total = 0",
                "    for byte in bytearray([5, 6]):",
                "        total += byte",
                "    print(total)",
                "    it: Iterator[int] = iter(bytearray([8, 9]))",
                "    for byte in it:",
                "        print(byte)",
                "    print(list(it))",
                "    return 0",
                "",
            ]
        ),
    )


def test_int_iterator_layout_dispatches_across_reassignment(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_iterlayout.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    it: Iterator[int] = iter(bytearray([20, 21]))",
                "    print(next(it))",
                "    it = iter([30, 31])",
                "    print(next(it))",
                "    print(list(it))",
                "    return 0",
                "",
            ]
        ),
    )


def test_bytearray_iterator_enters_the_mir_lane(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "r24_baiter_mir.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    ba = bytearray([97, 98, 99])",
                "    it: Iterator[int] = iter(ba)",
                "    print(next(it))",
                "    ba.clear()",
                "    print(next(it, 7))",
                "    return 0",
                "",
                "print(probe())",
                "",
            ]
        ),
    )
    out = tmp_path / "r24_baiter.mir"
    got = run_cli("compile", str(path), "--skip-check", "--strict", "--emit", "mir", "-o", str(out))
    assert got.returncode == 0, got.stderr
    text = out.read_text(encoding="utf-8")
    assert "call @rt:ps_iter_int_at" in text
    assert "call @rt:ps_ba_clear" in text
    assert "skipped (direct path)" not in text


def test_iter_of_iterator_is_same_cursor(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_iteriter.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [5, 6, 7]",
                "    it: Iterator[int] = iter(xs)",
                "    a: int = next(it)",
                "    it2: Iterator[int] = iter(it)",
                "    b: int = next(it2)",
                "    c: int = next(it)",
                "    return a * 100 + b * 10 + c",
                "",
            ]
        ),
    )


def test_list_drains_iterator(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_listdrain.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1, 2, 3, 4, 5]",
                "    it: Iterator[int] = iter(xs)",
                "    skip: int = next(it)",
                "    rest: list[int] = list(it)",
                "    again: list[int] = list(it)",
                "    return skip * 100 + len(rest) * 10 + len(again)",
                "",
            ]
        ),
    )


def test_map_and_filter_as_values(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_mapfilter.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def double(x: int) -> int:",
                "    return x * 2",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1, 2, 3, 4]",
                "    ys: Iterator[int] = map(double, xs)",
                "    doubled: list[int] = list(ys)",
                "    zs: Iterator[int] = filter(None, doubled)",
                "    total: int = 0",
                "    for v in map(double, zs):",
                "        total += v",
                "    return doubled[1] * 100 + total",
                "",
            ]
        ),
    )


def test_map_lambda_and_two_iterables(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_maplambda.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1, 2, 3]",
                "    ys: Iterator[int] = map(lambda v: v + 10, xs)",
                "    total: int = 0",
                "    for v in ys:",
                "        total += v",
                "    zs: list[int] = list(map(lambda a, b: a * b, xs, xs))",
                "    return total * 100 + zs[2]",
                "",
            ]
        ),
    )


def test_range_enumerate_zip_as_values(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_values.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    r: list[int] = range(2, 8, 2)",
                "    e: Iterator[tuple[int, int]] = enumerate(r, 5)",
                "    total: int = 0",
                "    for i, v in e:",
                "        total += i * 10 + v",
                "    zs: Iterator[tuple[int, int]] = zip(r, r)",
                "    prod: int = 0",
                "    for a, b in zs:",
                "        prod += a * b",
                "    return len(r) * 100 + total + prod",
                "",
            ]
        ),
    )


def test_reversed_as_value(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_reversed.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1, 2, 3]",
                "    rs: Iterator[int] = reversed(xs)",
                "    total: int = 0",
                "    for v in rs:",
                "        total += v",
                "    back: list[int] = list(reversed(xs))",
                "    return back[0] * 100 + total",
                "",
            ]
        ),
    )


def test_genexpr_materializes(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_genexpr.py",
        "\n".join(
            [
                "from typing import Iterable",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1, 2, 3, 4]",
                "    g: Iterable[int] = (x * 2 for x in xs)",
                "    total: int = 0",
                "    for v in g:",
                "        total += v",
                "    s: int = sum(x * x for x in xs)",
                "    return total * 100 + s",
                "",
            ]
        ),
    )


def test_stop_iteration_raises_and_catches(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_stopiter.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    xs: list[int] = [1]",
                "    it: Iterator[int] = iter(xs)",
                "    a: int = next(it)",
                "    total: int = a",
                "    try:",
                "        b: int = next(it)",
                "        total += b",
                "    except StopIteration:",
                "        total += 1000",
                "    try:",
                "        c: int = next(it)",
                "        total += c",
                "    except Exception:",
                "        total += 10000",
                "    return total",
                "",
            ]
        ),
    )


def test_iter_of_dict_keys_and_str(tmp_path: Path) -> None:
    _oracle_diff(
        tmp_path,
        "r24_dictkeys.py",
        "\n".join(
            [
                "from typing import Iterator",
                "",
                "def probe() -> int:",
                "    d: dict[str, int] = {'a': 1, 'b': 2}",
                "    n: int = 0",
                "    for k in iter(d):",
                "        n += d[k]",
                "    m: int = 0",
                "    for c in iter('ab'):",
                "        m += 10",
                "    return n * 10 + m",
                "",
            ]
        ),
    )


def test_iter_fences_on_non_sequences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "r24_baditer.py",
        "def probe() -> int:\n    it = iter(5)\n    return 0\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "bad.ll"))
    assert got.returncode == 3, got.stderr


def test_next_fences_on_plain_lists(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "r24_badnext.py",
        "def probe() -> int:\n    xs: list[int] = [1]\n    return next(xs)\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "bad2.ll"))
    assert got.returncode == 3, got.stderr


def test_next_iter_dict_first_key_is_not_a_full_materialization(tmp_path: Path) -> None:
    """Issue #1168: `next(iter(d))` on a dict lowers to the head peek
    (`ps_dict_first_key`), not a full `ps_dict_keys` materialization —
    the IR shape, plus an oracle diff over mutation and the empty map."""
    source = "\n".join(
        [
            "def probe() -> int:",
            "    d: dict[int, int] = {}",
            "    for i in range(8):",
            "        d[i] = i * i",
            "    a: int = next(iter(d))",
            "    d.pop(a)",
            "    b: int = next(iter(d))",
            "    v: int = d.pop(3)",
            "    d[3] = v",
            "    c: int = next(iter(d))",
            "    empty: dict[int, int] = {}",
            "    try:",
            "        next(iter(empty))",
            "        b = b + 1000",
            "    except StopIteration:",
            "        b = b + 100",
            "    return a + b * 10 + c * 100",
        ]
    )
    _oracle_diff(tmp_path, "r24_dicthead.py", source)
    run_cli("compile", str(tmp_path / "r24_dicthead.py"), "--emit", "ir", "-o", str(tmp_path / "r24_dicthead"))
    ir = (tmp_path / "r24_dicthead.ll").read_text()
    # The IR name rides the .ll artifact; the abi symbol must appear there.
    assert "@ps_dict_first_key" in ir
    assert "@ps_dict_keys" not in ir
