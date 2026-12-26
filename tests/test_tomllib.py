"""tomllib.loads lowers through a C TOML-to-JSON pass and the json.loads reader."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, run_cli, write_case

PROGRAM = """import tomllib


def ints() -> int:
    d: dict[str, int] = tomllib.loads("a = 1\\nb = 0x10\\nc = 0o17\\nd = 0b101\\ne = 1_000\\nf = -7\\n")
    return d["a"] + d["b"] + d["c"] + d["d"] + d["e"] + d["f"]


def floats() -> float:
    d: dict[str, float] = tomllib.loads("a = 2.0\\nb = -1.5e2\\nc = 1_0.5\\nd = 1e3\\n")
    return d["a"] + d["b"] + d["c"] + d["d"]


def special() -> float:
    d: dict[str, float] = tomllib.loads("a = inf\\nb = -inf\\n")
    return d["a"] + 1.0 if d["b"] < 0.0 else 0.0


def arrays() -> int:
    d: dict[str, list[int]] = tomllib.loads("a = [1, 2,\\n  3, # c\\n]\\nb = []\\n")
    return len(d["a"]) * 10 + len(d["b"]) + d["a"][2]


def tables() -> str:
    d: dict[str, dict[str, str]] = tomllib.loads(
        '[t]\\nk = "v"\\n[v]\\n"q r" = "w"\\n[w]\\nx = \\'lit\\\\n\\'\\n'
    )
    return d["t"]["k"] + d["v"]["q r"] + d["w"]["x"]


def dotted() -> int:
    d: dict[str, dict[str, dict[str, int]]] = tomllib.loads("[a.b]\\nx = 1\\n[a.c]\\nx = 2\\n")
    return d["a"]["b"]["x"] * 10 + d["a"]["c"]["x"]


def aot() -> int:
    d: dict[str, list[dict[str, int]]] = tomllib.loads("[[p]]\\nx = 1\\n[[p]]\\nx = 2\\n")
    return d["p"][0]["x"] * 10 + d["p"][1]["x"]


def inline() -> int:
    d: dict[str, dict[str, int]] = tomllib.loads("p = { x = 3, y = 4 }\\nq = {}\\n")
    return d["p"]["x"] * 10 + d["p"]["y"] + len(d["q"])


def multiline() -> str:
    q3: str = chr(34) + chr(34) + chr(34)
    s3: str = chr(39) + chr(39) + chr(39)
    bs: str = chr(92)
    nl: str = chr(10)
    tab: str = chr(9)
    doc: str = (
        "a = " + q3 + nl + "l1" + bs + nl + "   l2" + q3 + nl
        + "b = " + s3 + nl + "raw" + bs + "n" + nl + s3 + nl
        + "c = " + chr(34) + "t" + bs + "t" + bs + chr(34) + "s" + chr(34) + nl
    )
    d: dict[str, str] = tomllib.loads(doc)
    return d["a"] + "|" + d["b"] + "|" + d["c"]


def temporal() -> str:
    d: dict[str, str] = tomllib.loads(
        "date = 1979-05-27\\n"
        "time = 07:32:00.123456789\\n"
        "zero = 07:32:00.000\\n"
        "dt = 1979-05-27T07:32:00Z\\n"
        "offset = 1979-05-27 07:32:00+01:30\\n"
    )
    return str(d["date"]) + "|" + str(d["time"]) + "|" + str(d["zero"]) + "|" + str(d["dt"]) + "|" + str(d["offset"])


def dottedkeys() -> int:
    d: dict[str, dict[str, int]] = tomllib.loads("a.b = 1\\na.c = 2\\n")
    return d["a"]["b"] * 10 + d["a"]["c"]
"""

FUNCS = [
    "ints",
    "floats",
    "special",
    "arrays",
    "tables",
    "dotted",
    "aot",
    "inline",
    "multiline",
    "temporal",
    "dottedkeys",
]


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
@pytest.mark.parametrize("func", FUNCS)
def test_tomllib_matches_cpython(tmp_path: Path, func: str) -> None:
    path = write_case(tmp_path, "toml_case.py", PROGRAM)
    got = compile_run(tmp_path, path, func)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, func)


BAD_DOCS = [
    "a = 1\na = 2\n",
    "[t]\n[t]\n",
    "a = 0000-01-01\n",
    "a = 2023-02-29\n",
    "a = 24:00:00\n",
    "a = 07:32\n",
    "a = 1979-05-27T07:32:00+24:00\n",
    'a = "open\n',
    "a = 01\n",
    "a = \n",
    "a = [1, 2\n",
    "a = 1 b = 2\n",
    "a = 99999999999999999999\n",
    "a.b = 1\na = 2\n",
    "[[p]]\n[p]\n",
]


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
@pytest.mark.parametrize("doc", BAD_DOCS)
def test_tomllib_bad_documents_raise_value_error(tmp_path: Path, doc: str) -> None:
    source = (
        "import tomllib\n\n\n"
        "def f(s: str) -> int:\n"
        "    d: dict[str, int] = {}\n"
        "    try:\n"
        "        d = tomllib.loads(s)\n"
        "    except ValueError:\n"
        "        return 1\n"
        "    return len(d)\n"
    )
    path = write_case(tmp_path, "bad.py", source)
    got = compile_run(tmp_path, path, "f", repr([doc]))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "1\n"


def test_tomllib_load_matches_the_cpython_oracle(tmp_path: Path) -> None:
    doc = tmp_path / "cfg.toml"
    doc.write_text('name = "abc"\nhost = "xyz"\n', encoding="utf-8")
    source = (
        "import tomllib\n\n\n"
        "def f(path: str) -> str:\n"
        '    with open(path, "rb") as fh:\n'
        "        d: dict[str, str] = tomllib.load(fh)\n"
        '    return d["name"] + d["host"]\n'
    )
    path = write_case(tmp_path, "loadfile.py", source)
    args = repr([str(doc)])
    got = compile_run(tmp_path, path, "f", args)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f", args)


def test_tomllib_load_temporal_matches_the_cpython_print_shape(tmp_path: Path) -> None:
    doc = tmp_path / "cfg.toml"
    doc.write_text("stamp = 1979-05-27T07:32:00Z\n", encoding="utf-8")
    source = (
        "import tomllib\n\n\n"
        "def f(path: str) -> str:\n"
        '    with open(path, "rb") as fh:\n'
        "        d: dict[str, str] = tomllib.load(fh)\n"
        '    return str(d["stamp"])\n'
    )
    path = write_case(tmp_path, "loadtemporal.py", source)
    args = repr([str(doc)])
    got = compile_run(tmp_path, path, "f", args)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f", args)


def test_tomllib_load_inlined_open_reads_the_file_once(tmp_path: Path) -> None:
    # The file expression lowers exactly once: an inlined open must not open
    # the file twice (the read, decode and parse chain share one evaluation).
    doc = tmp_path / "cfg.toml"
    doc.write_text("port = 8080\n", encoding="utf-8")
    source = (
        "import tomllib\n\n\n"
        "def f(path: str) -> int:\n"
        '    d: dict[str, int] = tomllib.load(open(path, "rb"))\n'
        '    return d["port"]\n'
    )
    path = write_case(tmp_path, "loadinline.py", source)
    args = repr([str(doc)])
    got = compile_run(tmp_path, path, "f", args)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f", args)


def test_tomllib_load_nested_tables_match_the_oracle(tmp_path: Path) -> None:
    doc = tmp_path / "cfg.toml"
    doc.write_text('[server]\nhost = "h"\n[client]\nhost = "c"\n', encoding="utf-8")
    source = (
        "import tomllib\n\n\n"
        "def f(path: str) -> str:\n"
        '    with open(path, "rb") as fh:\n'
        "        d: dict[str, dict[str, str]] = tomllib.load(fh)\n"
        '    return d["server"]["host"] + d["client"]["host"]\n'
    )
    path = write_case(tmp_path, "loadnested.py", source)
    args = repr([str(doc)])
    got = compile_run(tmp_path, path, "f", args)
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "f", args)


def test_tomllib_load_refuses_a_text_mode_file(tmp_path: Path) -> None:
    # CPython raises TypeError unless the file is binary; the compile-native
    # answer to a runtime type error is the fence.
    path = write_case(
        tmp_path,
        "loadtext.py",
        "import tomllib\n\n\n"
        "def f(path: str) -> int:\n"
        "    with open(path) as fh:\n"
        "        d: dict[str, int] = tomllib.load(fh)\n"
        "    return 1\n",
    )
    got = run_cli("compile", str(path), "--emit", "ir", "--skip-check")
    assert got.returncode != 0
    assert "binary mode" in got.stderr + got.stdout


def test_tomllib_load_refuses_a_non_file(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "loadbytes.py",
        (
            "import tomllib\n\ndef f(fh: bytes) -> int:\n"
            "    d: dict[str, int] = tomllib.load(fh)  # type: ignore[arg-type]\n"
            "    return 1\n"
        ),
    )
    got = run_cli("compile", str(path), "--emit", "ir", "--skip-check")
    assert got.returncode != 0
    assert "binary mode" in got.stderr + got.stdout


def test_tomllib_loads_needs_the_annotation(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "bare.py",
        "import tomllib\n\ndef f() -> int:\n    return len(tomllib.loads('a = 1'))\n",
    )
    got = run_cli("compile", str(path), "--emit", "ir", "--skip-check")
    assert got.returncode != 0
    assert "PS1001" in got.stderr + got.stdout


def test_tomllib_loads_lowers(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "ok.py",
        "import tomllib\n\ndef f() -> int:\n    d: dict[str, int] = tomllib.loads('a = 1')\n    return d['a']\n",
    )
    got = run_cli("compile", str(path), "--emit", "llvm")
    assert got.returncode == 0, got.stderr
    ll = (tmp_path / "ok.ll").read_text()
    assert "@ps_toml_to_json" in ll
    assert "@ps_json_loads" in ll
