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
