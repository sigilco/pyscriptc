"""`Path.parts` prints as CPython's tuple, not the list the sequence rides (issue #1826)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_parts_print_byte_exact(tmp_path: Path) -> None:
    source = 'from pathlib import Path\n\ndef probe() -> int:\n    print(Path("/a/b/c.txt").parts)\n    return 0\n'
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_parts_single_element_trailing_comma_byte_exact(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "\n"
        "def probe() -> int:\n"
        '    print(Path("a").parts)\n'
        '    print(Path("/").parts)\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_parts_nested_in_a_list_byte_exact(tmp_path: Path) -> None:
    source = 'from pathlib import Path\n\ndef probe() -> int:\n    print([Path("/x/y").parts])\n    return 0\n'
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_parts_sequence_behavior_unchanged(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "\n"
        "def probe() -> int:\n"
        '    parts = Path("/a/b/c.txt").parts\n'
        "    print(parts[1], len(parts))\n"
        "    for part in parts:\n"
        "        print(part)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_parts_str_and_fstring_byte_exact(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path\n"
        "\n"
        "def probe() -> int:\n"
        '    print(str(Path("/m/n").parts))\n'
        '    parts = Path("/p/q").parts\n'
        '    print(f"got {parts}")\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout
