"""Call-table keyword and arity rows over the builtin and stdlib surface.

Each row lowers keywords by reordering them into the positional call the
runtime helper takes; an unknown form fences with a named PS code. Probes
diff stdout, stderr and the exit code against the CPython 3.14 oracle.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source


def _oracle(tmp_path: Path, name: str, source: str) -> None:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def _fence(tmp_path: Path, source: str, code: str, message: str) -> None:
    path = write_case(tmp_path, "fenced.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode != 0, got.stdout
    combined = got.stderr + got.stdout
    assert code in combined, combined
    assert message in combined, combined


def test_int_base_keyword_and_positional_match_cpython(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "bases.py",
        "\n".join(
            [
                "def run() -> int:",
                "    a: int = int('ff', base=16)",
                "    b: int = int('777', 8)",
                "    c: int = int('-0xff', base=16)",
                "    d: int = int('102', 3)",
                "    e: int = int('Zz', base=36)",
                "    f: int = int(b'caFe', 16)",
                "    g: int = int('1_0_1', 2)",
                "    h: int = int('0x_f', 16)",
                "    i: int = int('0b1_01', 2)",
                "    j: int = int(' 1_0 ', 10)",
                "    k: int = int('-1_0', 10)",
                "    print(a, b, c, d, e, f)",
                "    print(g, h, i, j, k)",
                "    return 0",
                "",
            ]
        ),
    )


def test_int_base_bad_underscores_raise_value_error(tmp_path: Path) -> None:
    # CPython's separator rules: one '_' between digits, none at an end,
    # none doubled, none next to a prefix letter. The message carries the
    # base and the repr'd literal, like CPython 3.14.
    for literal in ("'_1'", "'1_'", "'1__0'", "'0_x1'", "'0x__1'", "'0x1_'"):
        for base in (2, 16):
            path = write_case(tmp_path, "badus.py", f"print(int({literal}, {base}))\n")
            got = compile_run(tmp_path, path, "main")
            assert got.returncode != 0, literal
            expect = f"ValueError: invalid literal for int() with base {base}: {literal}"
            assert expect in got.stderr, (literal, got.stderr)


def test_int_base_unicode_whitespace_matches_cpython(tmp_path: Path) -> None:
    # The base form strips the Unicode space set, not just ASCII, and keeps
    # the file separators U+001C..U+001F as literal bytes.
    sources = [
        "print(int('\\u20031', 16))",
        "print(int('\\u00a01\\u00a0', 2))",
        "print(int('\\u202f42\\u202f', 10))",
        "print(int('\\u3000  7  \\u3000', 10))",
        "print(int(' 1 ', 16))",
    ]
    for index, body in enumerate(sources):
        path = write_case(tmp_path, f"uni{index}.py", f"def run() -> int:\n    {body}\n    return 0\n")
        got = compile_run(tmp_path, path, "run")
        assert got.returncode == 0, got.stderr
        assert got.stdout == oracle(path, "run"), body


def test_int_base_message_carries_the_repr(tmp_path: Path) -> None:
    # CPython 3.14 appends the repr'd literal to the base form too: ': x'.
    for expr, base in (("int('x', 2)", 2), ("int('0x', 16)", 16), ("int('0x1', 10)", 10), ("int('', 2)", 2)):
        path = write_case(tmp_path, "msg.py", f"print({expr})\n")
        got = compile_run(tmp_path, path, "main")
        assert got.returncode != 0, expr
        assert f"ValueError: invalid literal for int() with base {base}: " in got.stderr, got.stderr


def test_int_bad_base_raises_value_error(tmp_path: Path) -> None:
    # The ValueError message carries the base the caller gave, like CPython.
    for line in ("int('qq', 8)", "int('qq', base=8)"):
        path = write_case(tmp_path, "bad.py", f"def run() -> int:\n    print({line})\n    return 0\n")
        got = compile_run(tmp_path, path, "run")
        assert got.returncode != 0, line
        assert "ValueError: invalid literal for int() with base 8" in got.stderr, line


def test_int_out_of_i64_range_stays_a_value_error(tmp_path: Path) -> None:
    # Base 16 over the i64 ceiling raise ValueError, the int-str subset, not
    # CPython's bignum.
    path = write_case(
        tmp_path,
        "big.py",
        "def run() -> int:\n    print(int('fffffffffffffffffffffffffffffffffffff', 16))\n    return 0\n",
    )
    got = compile_run(tmp_path, path, "run")
    assert got.returncode != 0
    assert "ValueError" in got.stderr


def _fence(source: str, code: str, message: str) -> None:
    mod = lower_source(source)
    fences = mod["fences"]
    assert fences, source
    assert fences[0]["code"] == code, fences
    assert message in fences[0]["message"], fences


def test_int_unknown_forms_fence_with_named_codes() -> None:
    # Base 0 lowers through the runtime's inference row; out-of-range
    # constants fence with a named PS code and an unknown keyword names
    # itself.
    assert lower_source("x: int = int('18', base=0)\n")["fences"] == []
    _fence("x: int = int('18', base=99)\n", "PS2003", "int lowers base 0 or 2 to 36 only")
    _fence("x: int = int('ff', radix=16)\n", "PS2003", "unexpected keyword argument radix")
    _fence("x: int = int(255, base=16)\n", "PS2003", "takes a str or bytes value")
    _fence("x: int = int('ff', 16, base=10)\n", "PS2003", "base given more than once")


def test_open_encoding_read_write_match_cpython(tmp_path: Path) -> None:
    data = repr(str(tmp_path / "data.txt"))
    _oracle(
        tmp_path,
        "enc.py",
        "\n".join(
            [
                "def run() -> int:",
                f"    with open({data}, 'w', encoding='utf-8') as handle:",
                "        handle.write('alpha bravo\\ncharlie')",
                f"    with open({data}, 'r', encoding='utf-8') as handle:",
                "        s: str = handle.read()",
                "    print(s)",
                f"    with open({data}, encoding='ascii') as handle:",
                "        print(len(handle.read()) > 0)",
                "    return 0",
                "",
            ]
        ),
    )


def test_open_unknown_forms_fence_with_named_codes() -> None:
    # Unknown keyword names itself; a non-listed encoding names the set.
    _fence("with open('a', buffering=1) as h:\n    s: str = h.read()\n", "PS2003", "keyword buffering is not lowered")
    _fence(
        "with open('a', 'r', encoding='utf-16') as h:\n    s: str = h.read()\n", "PS2001", "utf-8, ascii, or latin-1"
    )
    _fence("with open('a', 'r', -1) as h:\n    s: str = h.read()\n", "PS2003", "buffering is not lowered")


def test_open_errors_read_write_match_cpython(tmp_path: Path) -> None:
    data = repr(str(tmp_path / "invalid.txt"))
    _oracle(
        tmp_path,
        "open_errors.py",
        "\n".join(
            [
                "def run() -> int:",
                f"    with open({data}, 'wb') as raw:",
                "        raw.write(b'a\\xff\\xe2\\x82A\\xf0\\x9f\\x92b\\xed\\xa0\\x80')",
                f"    with open({data}, encoding='utf-8', errors='replace') as handle:",
                "        print(handle.read())",
                f"    with open({data}, encoding='utf-8', errors='ignore') as handle:",
                "        print(handle.read())",
                f"    with open({data}, 'w', encoding='ascii', errors='replace') as out:",
                "        out.write('aéb')",
                f"    with open({data}, 'rb') as rawin:",
                "        print(rawin.read())",
                "    return 0",
                "",
            ]
        ),
    )


def test_open_errors_bad_forms_fence() -> None:
    _fence(
        "with open('a', errors='backslashreplace') as h:\n    s: str = h.read()\n",
        "PS2001",
        "strict, replace, or ignore",
    )
    _fence("with open('a', 'rb', errors='strict') as h:\n    b: bytes = h.read()\n", "PS2001", "binary mode")


def test_csv_reader_delimiter_matches_cpython(tmp_path: Path) -> None:
    try:
        _oracle(
            tmp_path,
            "csv_delim.py",
            "\n".join(
                [
                    "import csv",
                    "",
                    "def run() -> int:",
                    "    lines: list[str] = ['col1\\tcol2\\tcol3', 'a\\tb\\tc', 'x\\ty\\tz']",
                    "    rows = csv.reader(lines, delimiter='\\t')",
                    "    for row in rows:",
                    "        print(row[0], row[1], row[2])",
                    "    lines2: list[str] = ['1;2;3', '4;5;6']",
                    "    for r in csv.reader(lines2, delimiter=';'):",
                    "        print(r[0], r[1], r[2])",
                    "    with open('data.tsv', 'w') as f:",
                    "        f.write('h1\\th2\\nval1\\tval2\\n')",
                    "    with open('data.tsv', 'r') as f:",
                    "        for r in csv.reader(f, delimiter='\\t'):",
                    "            print(r[0], r[1])",
                    "    return 0",
                    "",
                ]
            ),
        )
    finally:
        target = Path("data.tsv")
        if target.exists():
            target.unlink()


def test_csv_reader_unknown_forms_fence_with_named_codes() -> None:
    _fence(
        "import csv\nrows = csv.reader(['a'], quotechar='\"')\n",
        "PS2003",
        "csv.reader keyword quotechar is not lowered",
    )
    _fence(
        "import csv\nrows = csv.reader(['a'], delimiter='tab')\n",
        "PS2003",
        '"delimiter" must be a 1-character string',
    )
    _fence("import csv\nrows = csv.reader(['a'], delimiter=123)\n", "PS2003", "csv.reader delimiter must be a str")


def test_enumerate_start_keyword_matches_cpython(tmp_path: Path) -> None:
    _oracle(
        tmp_path,
        "enum_start.py",
        "\n".join(
            [
                "def run() -> int:",
                "    items: list[str] = ['alpha', 'bravo', 'charlie']",
                "    for idx, item in enumerate(items, start=1):",
                "        print(idx, item)",
                "    for idx, item in enumerate(items, start=-3):",
                "        print(idx, item)",
                "    e = enumerate(items, start=10)",
                "    pair: tuple[int, str] = next(e)",
                "    print(pair[0], pair[1])",
                "    return 0",
                "",
            ]
        ),
    )


def test_enumerate_unknown_forms_fence_with_named_codes() -> None:
    _fence("for i, x in enumerate(['a'], 1, start=2):\n    pass\n", "PS2003", "enumerate start given more than once")
    _fence("for i, x in enumerate(['a'], step=1):\n    pass\n", "PS2003", "enumerate keyword step is not lowered")
    _fence("for i, x in enumerate(['a'], start='bad'):\n    pass\n", "PS1003", "enumerate start is int")


def test_open_newline_keyword_matches_cpython(tmp_path: Path) -> None:
    # newline="" - the csv-idiom spelling - asks for exactly the no
    # translation the streams already perform; newline=None is the default.
    _oracle(
        tmp_path,
        "nlkw.py",
        "\n".join(
            [
                "def run() -> int:",
                '    with open("/tmp/nlkw-probe.csv", "w", newline="") as f:',
                '        f.write("a,b\\n")',
                '    with open("/tmp/nlkw-probe.csv", newline="") as f:',
                "        print(f.read())",
                '    with open("/tmp/nlkw-probe.csv", newline=None) as f:',
                "        print(len(f.read()))",
                "    return 0",
                "",
            ]
        ),
    )


def test_open_newline_translating_spelling_fences() -> None:
    _fence(
        "\n".join(
            [
                "def run() -> int:",
                '    with open("/tmp/x", "w", newline="\\r\\n") as f:',
                '        f.write("a\\n")',
                "    return 0",
                "",
            ]
        ),
        "PS2001",
        "translation is not lowered",
    )


def test_bytes_constructor_shapes_match_cpython(tmp_path: Path) -> None:
    # bytes(list-of-int) range-checks each element, bytes(n) zero-fills,
    # bytes(str, encoding) is the utf-8 bytes the str already carries.
    _oracle(
        tmp_path,
        "bytesctor.py",
        "\n".join(
            [
                "def run() -> int:",
                "    b: bytes = bytes([255, 0, 16])",
                "    print(len(b), b[0], b[2])",
                "    print(b.hex())",
                "    c: bytes = bytes(4)",
                "    print(len(c), c[0])",
                '    print(bytes("hola ñ", encoding="utf-8").hex())',
                '    print(bytes("ab", "utf8").hex())',
                "    print(len(bytes()))",
                "    try:",
                "        bytes([256])",
                '        print("no raise")',
                "    except ValueError:",
                '        print("range-raised")',
                "    try:",
                "        bytes(-3)",
                '        print("no raise 2")',
                "    except ValueError:",
                '        print("count-raised")',
                "    return 0",
                "",
            ]
        ),
    )


def test_bytes_of_tuple_matches_cpython(tmp_path: Path) -> None:
    # bytes(tuple-of-int) unrolls the positional fields into the same list
    # the list form builds: the argument evaluates exactly once, in order.
    _oracle(
        tmp_path,
        "bytestuple.py",
        "\n".join(
            [
                "def make() -> tuple[int, int]:",
                '    print("evaluated")',
                "    return (68, 69)",
                "",
                "",
                "def run() -> int:",
                "    t: tuple[int, int, int] = (70, 71, 72)",
                "    print(bytes(t).decode())",
                "    print(bytes(make()).decode())",
                "    print(bytes((65, 66, 67)).decode(), len(bytes([68, 69])))",
                "    return 0",
                "",
            ]
        ),
    )


def test_zip_strict_matches_cpython(tmp_path: Path) -> None:
    # strict=True verifies at the loop's natural end, after partial iteration,
    # with the positional range-compressed message table CPython spells.
    _oracle(
        tmp_path,
        "zipstrict.py",
        "\n".join(
            [
                "def probe(la: list[int], lb: list[int], lc: list[int]) -> None:",
                "    try:",
                "        for a, b, c in zip(la, lb, lc, strict=True):",
                '            print("item", a, b, c)',
                '        print("clean")',
                "    except ValueError as e:",
                '        print("err:", e)',
                "",
                "",
                "def probe2(la: list[int], lb: list[int]) -> None:",
                "    try:",
                "        for a, b in zip(la, lb, strict=True):",
                '            print("item2", a, b)',
                '        print("clean2")',
                "    except ValueError as e:",
                '        print("err2:", e)',
                "",
                "",
                "def run() -> int:",
                "    probe2([1, 2], [3])",
                "    probe2([1], [2, 3])",
                "    probe([1], [1], [1, 2])",
                "    probe([1], [1, 2], [1])",
                "    probe([1, 2], [1], [1])",
                "    probe([1, 2], [1, 2], [1])",
                "    probe([1, 2], [1], [1, 2])",
                "    probe([1], [1, 2], [1, 2])",
                "    probe([1, 2, 3], [1, 2], [1])",
                "    probe([1], [1, 2, 3], [1, 2])",
                "    for a, b in zip([1, 2], [3, 4], strict=True):",
                "        print(a, b)",
                "    return 0",
                "",
            ]
        ),
    )


def test_zip_strict_computed_flag_and_value_form(tmp_path: Path) -> None:
    # The flag rides as a value so a computed bool works, and the iterator
    # form of zip accepts the keyword the same way.
    _oracle(
        tmp_path,
        "zipstrictval.py",
        "\n".join(
            [
                "def run() -> int:",
                "    pairs = zip([1, 2], [3, 4], strict=True)",
                "    for p in pairs:",
                "        print(p)",
                "    flag = len([1]) > 0",
                "    try:",
                "        for a, b in zip([1, 2], [3], strict=flag):",
                '            print("x", a, b)',
                "    except ValueError as e:",
                '        print("computed:", e)',
                "    return 0",
                "",
            ]
        ),
    )


def test_str_bytes_iterable_consumers(tmp_path: Path) -> None:
    # list of a str is its one-character strs, of bytes its byte ints;
    # sorted/min/max materialize either through the same comprehension
    # lowering, so the empty sequence raises CPython's own message.
    _oracle(
        tmp_path,
        "strconsumers.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print(list('xy'))",
                "    print(list('héllo'))",
                "    print(list(b'ab'))",
                "    print(list(''))",
                "    print(sorted('ba'))",
                "    print(sorted('cab', reverse=True))",
                "    print(sorted(b'ba'))",
                "    print(max('abc'), min('abc'))",
                "    print(max(b'abc'), min(b'abc'))",
                "    try:",
                "        min('')",
                "    except ValueError as e:",
                "        print('ve:', e)",
                "    print(sorted('fedcba', key=lambda x: x))",
                "    return 0",
                "",
            ]
        ),
    )
