"""R16: the full `%` spec set and `str.format` run one runtime engine.

Each probe joins the renderings so one compile + oracle comparison covers
width, precision, flags, grouping, conversions, keyed `%(name)` fields,
kwargs, item fields, and nested spec interpolation.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, run_cli, write_case

_PERCENT = """
def probe() -> str:
    a: str = "%05d|%-5d|%+d|% d|%5.3d|%hd|%i" % (3, 7, 9, 9, 5, 300, 2)
    b: str = "%x|%#x|%x|%o|%#o" % (255, 255, -1, 8, 8)
    c: str = "%.2f|%10.3e|%g|%G|%f" % (1234.56789, 1234.56789, 1.0, 1e-7, 2.5)
    d: str = "%*d|%.*f|%5.2s|%r|%a|%c|%5c" % (6, 4, 2, 2.34567, "abcdef", "it's", "x", 65, 66)
    e: str = "%s|%d|%r" % (True, True, True)
    f: str = "%r|%a" % (b"ab", b"ab")
    g: str = "%d|%s|%s%%" % (1.9, "end", "!")
    return a + "/" + b + "/" + c + "/" + d + "/" + e + "/" + f + "/" + g
"""

_MAP = """
def probe() -> str:
    d: dict[str, int] = {"k": 2}
    s: dict[int, str] = {1: "x"}
    a: str = "%s" % {"a": 1, "b": 2}
    b: str = "%(k)05d|%(k)r" % d
    c: str = "%s" % s
    return a + "/" + b + "/" + c
"""


_BUILTIN_FORMAT = """
def probe() -> str:
    x: float = 123.34
    a: str = format(x, "00") + "|" + format(x, "00e") + "|" + format(x, "00.10f")
    b: str = format(1234.56, ".4") + "|" + format(99.99, ".3") + "|" + format(999.99, ".4")
    c: str = format(0.0000123456, ".3") + "|" + format(1.23456789, "") + "|" + format(1.23456789)
    c = c + "|" + format(99.99, "#.3")
    d: str = format(42, "05d") + "|" + format(255, "#x") + "|" + format("hi", ">6")
    e: str = format(True, "d") + "|" + format(True, "") + "|" + format(b"x", "")
    f: str = format(1.23456789, ">12") + "|" + format(1e20, "#") + "|" + format(1234.0, "012,")
    f = f + "|" + format(1234, "012,")
    return a + "/" + b + "/" + c + "/" + d + "/" + e + "/" + f
"""

_DOT = """
def probe() -> str:
    a: str = "{}-{}|{a} {}".format(1, "a", 2, a=7)
    b: str = "{0} {0} {1}".format(3, "q")
    c: str = "{:08.2f}|{:>06.2f}|{:=8}|{:+08.2f}".format(-1.5, -1.5, -3, 1.5)
    d: str = "{:*>8}|{:^9}|{:,}|{:_}|{:#_x}".format("hi", "ab", 1234567, 255, 255)
    e: str = "{:_b}|{:.1%}|{:.3}|{:g}|{:n}".format(255, 0.5, 1.0, 1.0, 1.0)
    f: str = "{1[0]}|{0[k]}|{2:{3}}".format({"k": 9}, "zq", 3, "5d")
    g: str = "{!r}|{!r}".format("r", b"x")
    h: str = "{:>6}|{}|{:d}".format(True, True, True)
    i: str = "{}".format({"m": 1})
    return a + "/" + b + "/" + c + "/" + d + "/" + e + "/" + f + "/" + g + "/" + h + "/" + i
"""


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_percent_specs_match_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "percent_specs.py", _PERCENT)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_percent_mapping_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "percent_map.py", _MAP)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_str_format_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "str_format.py", _DOT)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_builtin_format_matches_cpython(tmp_path: Path) -> None:
    path = write_case(tmp_path, "builtin_format.py", _BUILTIN_FORMAT)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_builtin_format_nonempty_bytes_spec_stays_fenced() -> None:
    from pyscriptc.lower import lower_source

    fences = lower_source("def probe(x: bytes) -> str:\n    return format(x, 's')\n")["fences"]
    assert any(fence["code"] == "PS2002" and "call to format is not lowered" in fence["message"] for fence in fences)


def test_builtin_format_dynamic_spec_stays_fenced() -> None:
    from pyscriptc.lower import lower_source

    dynamic = lower_source("def probe(x: float, spec: str) -> str:\n    return format(x, spec)\n")["fences"]
    assert dynamic and dynamic[0]["code"] == "PS2002"
    assert "call to format is not lowered" in dynamic[0]["message"]

    braced = lower_source("def probe(x: float) -> str:\n    return format(x, '{')\n")["fences"]
    assert braced and braced[0]["code"] == "PS2002"
    assert "call to format is not lowered" in braced[0]["message"]


def test_new_style_int_precision_raises_like_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "int_precision.py",
        "\n".join(
            [
                "def probe() -> str:",
                "    out: str = '%05.3d' % 1",
                "    try:",
                "        format(1, '.3')",
                "        out += '|miss'",
                "    except ValueError as e:",
                "        out += '|' + str(e)",
                "    try:",
                "        '{:.3}'.format(1)",
                "        out += '|dot-miss'",
                "    except ValueError as e:",
                "        out += '|' + str(e)",
                "    try:",
                "        format(True, '.3x')",
                "        out += '|bool-miss'",
                "    except ValueError as e:",
                "        out += '|' + str(e)",
                "    return out",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_format_minus_and_string_spec_errors_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "format_sign.py",
        "\n".join(
            [
                "def probe() -> str:",
                "    out: str = format(1, '-') + '|' + format(-1, '-') + '|' + format(1.5, '-')",
                "    try:",
                "        format('x', ' ')",
                "        out += '|space-miss'",
                "    except ValueError as e:",
                "        out += '|' + str(e)",
                "    try:",
                "        format('x', ',')",
                "        out += '|group-miss'",
                "    except ValueError as e:",
                "        out += '|' + str(e)",
                "    return out",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_percent_of_unformattable_stays_fenced(tmp_path: Path) -> None:
    path = write_case(
        tmp_path, "percent_set.py", 'def probe() -> str:\n    xs: set[int] = {1, 2}\n    return "%s" % xs\n'
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "x.ll"))
    assert got.returncode == 3, got.stderr
    assert "PS2002" in got.stderr, got.stderr


def test_format_kwargs_unpack_stays_fenced(tmp_path: Path) -> None:
    path = write_case(tmp_path, "format_unpack.py", 'def probe() -> str:\n    return "{a}".format(**{"a": 1})\n')
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "x.ll"))
    assert got.returncode == 3, got.stderr
    assert "PS2003" in got.stderr, got.stderr


def test_percent_s_of_an_exception_matches_cpython(tmp_path: Path) -> None:
    # `%s` of an exception is str(exc) exactly: the conversion consumes
    # verbatim text, so rewriting the argument through the ordinary str
    # lowering keeps the output byte-exact. Positions, widths and mixed
    # arguments included; `%r` keeps its honest fence.
    path = write_case(
        tmp_path,
        "percent_exc.py",
        "\n".join(
            [
                "def probe() -> str:",
                "    try:",
                "        raise ValueError('boom')",
                "    except ValueError as exc:",
                "        a: str = '%s' % exc",
                "        b: str = 'mid %s end' % exc",
                "        c: str = '%s and %s' % ('x', exc)",
                "        d: str = '%5s|%-8s.' % (exc, exc)",
                "        return a + '/' + b + '/' + c + '/' + d",
                "    return 'unreachable'",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe"), got.stdout


def test_percent_s_of_a_path_matches_cpython(tmp_path: Path) -> None:
    # `%s` of a Path is str(path) exactly: the conversion the engine
    # applies to a string is the identity, so the rewrite stays
    # byte-exact. `%r` keeps its honest fence.
    path = write_case(
        tmp_path,
        "percent_path.py",
        "\n".join(
            [
                "from pathlib import Path",
                "",
                "def run() -> int:",
                "    p: Path = Path('/tmp/x/y.txt')",
                "    print('%s' % p)",
                "    print('pre %s post' % p)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run"), got.stdout


def test_percent_r_of_an_exception_stays_fenced(tmp_path: Path) -> None:
    # `%r` of the pre-stringified form would double-repr: the engine applies
    # its own conversion to whatever the argument is, so the correct fix
    # wants runtime-level support and the fence stays honest meanwhile.
    path = write_case(
        tmp_path,
        "percent_repr_exc.py",
        "def probe() -> str:\n"
        "    try:\n"
        "        raise ValueError('x')\n"
        "    except ValueError as exc:\n"
        "        return '%r' % exc\n"
        "    return ''\n",
    )
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "x.ll"))
    assert got.returncode == 3, got.stderr
    assert "PS2004" in got.stderr, got.stderr
