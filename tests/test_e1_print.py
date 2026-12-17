"""E1 item 2: `print` lowers to a runtime stdout write.

The compiler routes `print` through the builtin call surface (restlower) with
a closed value set: str, int, float, bool, space-separated, newline ended.
`sep=`, `end=`, and `file=` stay fenced. Both the synthesized entry and
regular functions carry the write. Float text is the CPython `str(float)`
spelling via the same runtime conversion `str()` uses.
"""

from __future__ import annotations

import sys
from pathlib import Path

from tests.test_gates import compile_run, run_cli, write_case
from tests.test_spike import ROOT

from pyscriptc.lower import lower_source
from pyscriptc.tirserde import dict_to_node, dict_to_type


def _entry(mod: dict) -> dict | None:
    return next((fn for fn in mod["functions"] if fn["name"] == mod["entry"]), None)


def test_print_single_and_multi_arg_lower_without_fences() -> None:
    mod = lower_source(
        """
def shout(text: str) -> None:
    print(text)
    print(text, 42, 1.5, True)


print("hello", 42)
"""
    )
    assert mod["fences"] == []
    entry = _entry(mod)
    assert entry is not None and entry["name"] == "main"
    shout = next(fn for fn in mod["functions"] if fn["name"] == "shout")
    assert [dict_to_node(stmt).kind for stmt in entry["body"]] == ["expr"]
    assert [dict_to_node(stmt).kind for stmt in shout["body"]] == ["expr", "expr"]
    for stmt in [*entry["body"], *shout["body"]]:
        node = dict_to_node(stmt)
        expr = node.expr
        callee_src = expr["callee"] if isinstance(expr, dict) else expr.callee
        typ_src = expr["type"] if isinstance(expr, dict) else expr.type
        callee = dict_to_node(callee_src)
        typ = dict_to_type(typ_src) if isinstance(typ_src, dict) else typ_src
        assert callee.kind == "builtin" and callee.name == "print"
        assert typ.kind == "none"


def test_print_in_entry_prints_like_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "script.py",
        "\n".join(
            [
                "def f(x: int) -> int:",
                "    return x * 2",
                "",
                "",
                'print("hello", 42)',
                "print(f(21))",
                'print("done")',
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "script"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "hello 42\n42\ndone\n"


def test_print_in_function_and_entry_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "mixed.py",
        "\n".join(
            [
                "def report(n: int) -> None:",
                "    print('n =', n, 1.5, True, False)",
                "",
                "",
                "print('start')",
                "report(7)",
                "print(-0.5, 300)",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "mixed"))
    assert got.returncode == 0, got.stderr
    expect = "start\nn = 7 1.5 True False\n-0.5 300\n"
    assert got.stdout == expect == oracle_script(path)


def oracle_script(path: Path) -> str:
    import subprocess

    proc = subprocess.run(
        [sys.executable, str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def test_print_float_text_is_cpython_str(tmp_path: Path) -> None:
    # The float spelling comes from the same conversion str() uses:
    # shortest round-trip, always a .0 or an exponent. 0.1+0.2 must not
    # collapse, and the exponent form keeps CPython's two-digit e+NN.
    path = write_case(
        tmp_path,
        "floats.py",
        "\n".join(
            [
                "print(0.1 + 0.2)",
                "print(1.5, 2.0, -0.25)",
                "print(1e16)",
                "print(1e-5)",
                "print(2.5e-300)",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "floats"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle_script(path)


def test_print_empty_call_prints_a_bare_newline(tmp_path: Path) -> None:
    path = write_case(tmp_path, "bare.py", "print()\nprint(1)\n")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "bare"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle_script(path)


def test_print_sep_end_kwargs_lower() -> None:
    for kw in ("sep='|'", "end=''"):
        mod = lower_source(f"print(1, {kw})\n")
        assert mod["fences"] == [], kw


def test_print_file_kwarg_fences() -> None:
    mod = lower_source("print(1, file=sys.stderr)\n")
    assert len(mod["fences"]) == 1
    fence = mod["fences"][0]
    assert fence["code"] == "PS2002"
    assert "print file= takes sys.stdout or sys.stderr" in fence["message"]


def test_call_entry_prints_a_bool_result(tmp_path: Path) -> None:
    """The synthesized `--call` entry prints a bool return like CPython."""
    path = write_case(tmp_path, "boolret.py", "def probe() -> bool:\n    return 1 < 2\n")
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "probe", "-o", str(tmp_path / "boolret"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "True\n"


def test_print_file_kwarg_lowers() -> None:
    for stream in ("sys.stdout", "sys.stderr"):
        mod = lower_source(f"import sys\nprint(1, file={stream})\n")
        assert mod["fences"] == [], stream


def test_print_to_stderr_links_and_writes_to_stderr(tmp_path: Path) -> None:
    """`print(file=sys.stderr)` must link and write to the stderr stream.

    On Darwin `stderr` is a macro for `__stderrp`, so naming the symbol
    directly failed the link; the runtime hands the FILE* over instead.
    """
    path = write_case(
        tmp_path,
        "to_stderr.py",
        "\n".join(
            [
                "import sys",
                "def report() -> None:",
                "    print('to-stderr', file=sys.stderr)",
                "    print('to-stdout', file=sys.stdout)",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--call", "report", "-o", str(tmp_path / "to_stderr"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "to-stdout\n"
    assert got.stderr == "to-stderr\n"


def test_print_value_outside_the_scalar_set_fences() -> None:
    mod = lower_source(
        """
items: list[int | None] = [1, None]
print(items)
"""
    )
    assert len(mod["fences"]) == 1
    fence = mod["fences"][0]
    assert fence["code"] == "PS2003"
    assert "print is lowered for str, int, float, bool, bytes and list/dict/set values" in fence["message"]


def test_print_nested_containers_lower_without_fences() -> None:
    mod = lower_source(
        """
def show(grid: list[list[int]], table: dict[str, list[int]], bags: list[set[str]]) -> None:
    print(grid)
    print(table)
    print(bags)
"""
    )
    assert mod["fences"] == []


def test_print_star_args_and_double_star_fence() -> None:
    starred = lower_source(
        """
args: list[int] = [1, 2]
print(*args)
"""
    )
    assert starred["fences"][0]["code"] == "PS2002"
    assert "print of a positional spread is not lowered" in starred["fences"][0]["message"]
    splatted = lower_source("print(**{})\n")
    assert splatted["fences"][0]["code"] == "PS2002"
    assert "keyword forwarding (**kwargs)" in splatted["fences"][0]["message"]
    display = lower_source(
        """
def run() -> int:
    print(*[1, 2])
    return 0
"""
    )
    assert display["fences"] == []
    fence = [f for fn in display["functions"] for f in fn.get("fences", [])]
    assert fence == []


def test_print_in_entry_loop_matches_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "loop.py",
        "\n".join(
            [
                "def square(n: int) -> int:",
                "    return n * n",
                "",
                "",
                "for i in range(4):",
                "    print(i, square(i))",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "loop"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "0 0\n1 1\n2 4\n3 9\n"


def test_print_matches_cpython_oracle(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "kitchen.py",
        "\n".join(
            [
                "def label(name: str) -> str:",
                "    return name",
                "",
                "",
                'print(label("ada"), 1843)',
                "print(True, False, 0, -1)",
                "print(1000000, 0.001)",
                "print()",
                'print("end")',
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle_script(path)


def test_print_exception_instance_matches_cpython(tmp_path: Path) -> None:
    # An exception instance prints its str(): the message for a plain
    # raise, the repr'd argument for KeyError (CPython's str(KeyError)).
    path = write_case(
        tmp_path,
        "excprint.py",
        "\n".join(
            [
                "try:",
                "    raise KeyError('missing')",
                "except KeyError as err:",
                "    print('caught', err)",
                "try:",
                "    raise ValueError('bad')",
                "except ValueError as err:",
                "    print(err)",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "excprint"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle_script(path)


def test_print_containers_with_tuple_elements_matches_cpython(tmp_path: Path) -> None:
    # list/dict/set of tuples ride the same repr spec: the `u` element
    # spec frames each tuple_N field (len byte + field spec) and the
    # runtime reads the %cls struct fields at their ABI offsets.
    path = write_case(
        tmp_path,
        "tupleprint.py",
        "\n".join(
            [
                "print(list(zip('ab', range(2))))",
                "print(list(enumerate('xy', 1)))",
                "print([(a, b) for a in range(3) for b in range(a)])",
                "print([(True, 2.5, 'z'), (False, -0.5, 'q')])",
                "print({1: (2, 'x'), 3: (4, 'y')})",
                "print([((1, 'x'), 2.5), ((3, 'z'), -1.0)])",
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "tupleprint"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle_script(path)


def test_print_flush_and_stream_keywords(tmp_path: Path) -> None:
    # flush=True splices the stream flush after the write; flush=False is the
    # no-op default; file=sys.stderr keeps its stream. The stdout text is
    # byte-identical either way - the flush is an ordering guarantee a pipe
    # capture cannot observe, so the test pins acceptance and the output.
    path = write_case(
        tmp_path,
        "flush.py",
        "\n".join(
            [
                "import sys",
                "",
                'print("out")',
                'print("err", file=sys.stderr)',
                'print("flushed", flush=True)',
                'print("unflushed", flush=False)',
                "",
            ]
        ),
    )
    got = run_cli("compile", str(path), "--run", "--emit", "bin", "--call", "main", "-o", str(tmp_path / "flush"))
    assert got.returncode == 0, got.stderr
    assert got.stdout == "out\nflushed\nunflushed\n"
    assert "err\n" in got.stderr
