"""Two-worlds receipt: ini parsing byte-identical interpreted/compiled,
with CPython configparser as the oracle for the shared shapes."""

from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
BIN = HERE / "ininative-bin"

DOC = (
    "# a comment\n"
    "[core]\n"
    "indent_style = space\n"
    "continuation = first\n"
    "    second line joins\n"
    "emptykey =\n"
    "CaseKey = MiXeD\n"
    "\n"
    "[build]\n"
    "; another comment\n"
    "debug = true\n"
    "path = /tmp/x\n"
    "\n"
    "[DEFAULT]\n"
    "fallback = yes\n"
)


def _compiled_binary() -> None:
    if BIN.exists():
        return
    prog = Path(tempfile.mkdtemp(prefix="iniprog_")) / "iniprog"
    prog.mkdir()
    shutil.copytree(PKG / "ininative", prog / "ininative")
    shutil.copy(PKG / "ininative" / "__main__.py", prog / "__main__.py")
    out = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(prog),
            "--skip-check",
            "--emit",
            "bin",
            "-o",
            str(BIN),
        ],
        capture_output=True,
        timeout=900,
    )
    assert out.returncode == 0, out.stderr.decode()[-500:]


def _run(args: list[str], env_extra: dict[str, str]) -> str:
    env = dict(os.environ)
    env.update(env_extra)
    out = subprocess.run(args, capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    return out.stdout


def test_parse_byte_identical_both_worlds() -> None:
    _compiled_binary()
    py_out = _run([sys.executable, "-m", "ininative"], {"PYTHONPATH": str(PKG)})
    bin_out = _run([str(BIN)], {})
    assert "core.indent_style: space" in py_out
    assert "build.fallback: yes" in py_out
    assert py_out == bin_out


def test_oracle_agreement() -> None:
    """configparser(raw) agrees on the shared shapes: section reads,
    continuation joining, empty values, case-insensitive keys, DEFAULT
    fallback."""
    sys.path.insert(0, str(PKG))
    import importlib

    ininative = importlib.import_module("ininative")

    mine = ininative.parse(DOC)
    oracle = configparser.ConfigParser(allow_no_value=True, interpolation=None)
    oracle.read_string(DOC)

    assert mine.get("core", "indent_style") == oracle.get("core", "indent_style")
    assert mine.get("core", "continuation") == oracle.get("core", "continuation")
    assert mine.get("core", "emptykey") == oracle.get("core", "emptykey")
    # case-insensitive key lookup
    assert mine.get("core", "casekey") == oracle.get("core", "casekey")
    assert mine.get("build", "debug") == oracle.get("build", "debug")
    # DEFAULT fallback: a key only in DEFAULT answers through any section
    assert mine.get("build", "fallback") == oracle.get("build", "fallback")
    assert oracle.get("build", "fallback") == "yes"


def test_file_roundtrip() -> None:
    sys.path.insert(0, str(PKG))
    import importlib

    ininative = importlib.import_module("ininative")
    path = str(HERE / "fixture.ini")
    with open(path, "w") as fh:
        fh.write(DOC)
    ini = ininative.parse_file(path)
    assert ini.get("core", "indent_style") == "space"
    assert ini.has_section("build")
    assert not ini.has_section("nosuch")
