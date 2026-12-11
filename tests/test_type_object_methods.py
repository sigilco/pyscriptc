"""Type-object methods: `bytes.fromhex` and the dispatch family (issue #1641).

The receiver of `bytes.fromhex(...)` is the type object itself, not a value.
The compiler intercepts the builtin type names in call position and lowers
the staticmethods in the table; methods outside the table fence by name.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, write_case


def _run(tmp_path: Path, name: str, source: str) -> str:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    return got.stdout


def test_fromhex_matches_cpython(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    print(bytes.fromhex('ff00aa'))",
            "    print(bytes.fromhex(''))",
            "    print(len(bytes.fromhex('de ad be ef')))",
            "    return 0",
            "",
        ]
    )
    expected = "\n".join(
        [
            str(bytes.fromhex("ff00aa")),
            str(bytes.fromhex("")),
            str(len(bytes.fromhex("de ad be ef"))),
        ]
    )
    assert _run(tmp_path, "fh_basic.py", source) == expected + "\n0\n"


def test_fromhex_skips_ascii_whitespace(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    print(bytes.fromhex('66 6f 6f'))",
            "    print(bytes.fromhex('66\\t6f\\n6f'))",
            "    return 0",
            "",
        ]
    )
    expected = "\n".join(
        [
            str(bytes.fromhex("66 6f 6f")),
            str(bytes.fromhex("66\t6f\n6f")),
        ]
    )
    assert _run(tmp_path, "fh_ws.py", source) == expected + "\n0\n"


def test_fromhex_error_is_value_error(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    try:",
            "        bytes.fromhex('zz')",
            "        print('no raise')",
            "    except ValueError:",
            "        print('raised')",
            "    try:",
            "        bytes.fromhex('abc')",
            "        print('no raise')",
            "    except ValueError:",
            "        print('raised')",
            "    return 0",
            "",
        ]
    )
    assert _run(tmp_path, "fh_err.py", source) == "raised\nraised\n0\n"


def test_fromhex_expression_position(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    b: bytes = bytes.fromhex('6869')",
            "    print(b + bytes.fromhex('21'))",
            "    return 0",
            "",
        ]
    )
    expected = str(bytes.fromhex("6869") + bytes.fromhex("21"))
    assert _run(tmp_path, "fh_expr.py", source) == expected + "\n0\n"


def test_type_object_method_outside_table_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    t: dict[int, str] = str.maketrans({'a': 'b'})",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "fh_fence.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode != 0
    assert "str.maketrans is a type-object method and is not in the lowered subset" in got.stderr


def test_fromkeys_matches_cpython(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    d: dict[str, int] = dict.fromkeys(['a', 'b'], 0)",
            "    print(d['a'], len(d))",
            "    print(dict.fromkeys(['x'], 7)['x'])",
            "    e: dict[str, str] = dict.fromkeys(['k'], 'v')",
            "    print(e['k'])",
            "    return 0",
            "",
        ]
    )
    assert _run(tmp_path, "fk_basic.py", source) == "0 2\n7\nv\n0\n"


def test_fromkeys_shares_one_default_object(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    seed: list[int] = []",
            "    d: dict[str, list[int]] = dict.fromkeys(['a', 'b'], seed)",
            "    d['a'].append(1)",
            "    print(d['b'])",
            "    return 0",
            "",
        ]
    )
    assert _run(tmp_path, "fk_share.py", source) == "[1]\n0\n"


def test_fromkeys_evaluates_operands_once_in_order(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def keys() -> list[str]:",
            "    print('keys eval')",
            "    return ['a', 'b']",
            "",
            "def dflt() -> int:",
            "    print('dflt eval')",
            "    return 5",
            "",
            "def run() -> int:",
            "    d: dict[str, int] = dict.fromkeys(keys(), dflt())",
            "    print(sorted(d))",
            "    return 0",
            "",
        ]
    )
    assert _run(tmp_path, "fk_order.py", source) == "keys eval\ndflt eval\n['a', 'b']\n0\n"


def test_fromkeys_without_default_fences(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    d: dict[str, int] = dict.fromkeys(['a'])",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "fk_nodefault.py", source)
    got = compile_run(tmp_path, path, "run", extra=["--skip-check"])
    assert got.returncode != 0
    assert "dict.fromkeys without a default fills None" in got.stderr
