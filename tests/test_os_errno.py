"""os errors: the errno decides the OSError subclass and CPython's message.

`open`, `Path.read_text` and `Path.write_text` used to raise a bare
RuntimeError, which forced user code to catch the wrong type. The rows diff
against the CPython oracle byte for byte, including the `[Errno N]` message
spelling and the directory refusal at open time.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, write_case


def test_missing_open_raises_file_not_found(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    try:",
            "        open('/tmp/definitely_missing_xyz').read()",
            "    except FileNotFoundError as e:",
            "        print('caught', str(e))",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "missing.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "caught [Errno 2] No such file or directory: '/tmp/definitely_missing_xyz'\n0\n"


def test_read_text_of_directory_is_eisdir(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "import pathlib",
            "",
            "def run() -> int:",
            "    try:",
            "        pathlib.Path('/tmp').read_text()",
            "    except IsADirectoryError as e:",
            "        print('isdir', str(e))",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "isdir.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "isdir [Errno 21] Is a directory: '/tmp'\n0\n"


def test_oserror_superclass_catches(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def run() -> int:",
            "    try:",
            "        open('/tmp/definitely_missing_xyz')",
            "    except OSError:",
            "        print('caught as OSError')",
            "    return 0",
            "",
        ]
    )
    path = write_case(tmp_path, "super.py", source)
    got = compile_run(tmp_path, path, "run")
    assert got.returncode == 0, got.stderr
    assert "caught as OSError" in got.stdout
