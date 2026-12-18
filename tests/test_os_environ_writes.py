"""`os.environ[key] = value` and `os.environ.setdefault` lower through setenv (issue #1819)."""

import os

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_environ_write_and_read_byte_exact(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    os.environ["PS_T_W1"] = "42"\n'
        '    print(os.environ["PS_T_W1"])\n'
        '    print("PS_T_W1" in os.environ)\n'
        '    os.environ["PS_T_W1"] = "43"\n'
        '    print(os.environ["PS_T_W1"])\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_environ_setdefault_byte_exact(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    print(os.environ.setdefault("PS_T_S1", "first"))\n'
        '    print(os.environ.setdefault("PS_T_S1", "second"))\n'
        '    print(os.environ["PS_T_S1"])\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_environ_setdefault_one_arg_fences(tmp_path: Path) -> None:
    """Unlike dict.setdefault, the environ spelling requires both arguments -
    CPython raises TypeError for the one-arg form, so the compile fences."""
    source = 'import os\n\ndef probe() -> int:\n    print(os.environ.setdefault("PS_T_S2"))\n    return 0\n'
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "PS2003" in got.stderr


def test_environ_write_non_str_fences(tmp_path: Path) -> None:
    source = 'import os\n\ndef probe() -> int:\n    os.environ["PS_T_W2"] = 42\n    return 0\n'
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "PS1003" in got.stderr
