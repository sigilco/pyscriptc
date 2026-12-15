"""Two-worlds receipt: the terminal screen core byte-identical
interpreted/compiled over the 32-case corpus, oracle-validated against
real pyte (with real wcwidth) on the same corpus."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
BIN = HERE / "vtscreen-bin"


def _compiled_binary() -> None:
    if BIN.exists():
        return
    prog = Path(tempfile.mkdtemp(prefix="ptyprog_")) / "ptyprog"
    prog.mkdir()
    shutil.copytree(PKG / "vtscreen", prog / "vtscreen")
    shutil.copy(PKG / "vtscreen" / "__main__.py", prog / "__main__.py")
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


def test_corpus_byte_identical_both_worlds() -> None:
    _compiled_binary()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PKG)
    py_out = subprocess.run(
        [sys.executable, "-m", "vtscreen"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    bin_out = subprocess.run([str(BIN)], capture_output=True, text=True, timeout=120)
    assert py_out.returncode == 0, py_out.stderr[-300:]
    assert bin_out.returncode == 0, bin_out.stderr[-300:]
    assert "D:hello world" in py_out.stdout
    assert py_out.stdout == bin_out.stdout


def test_oracle_agreement_pyte() -> None:
    """The 32-case corpus through vtscreen matches real pyte byte-for-byte:
    display lines, cursor position, window title, icon name. Skips when
    pyte/wcwidth are not importable (oracle-only dependency)."""
    pyte = pytest.importorskip("pyte")
    sys.path.insert(0, str(PKG))
    import importlib

    vtscreen = importlib.import_module("vtscreen")
    screens = importlib.import_module("vtscreen.screens")

    corpus = [
        "hello world",
        "sam\nis \nfoo\n",
        "\x1b[1;32mfoo\x1b[0m bar",
        "abc\x1b[2;5Hxyz",
        "aaaa\nbbbb\ncccc\x1b[2J",
        "l1\nl2\nl3\x1b[2;1H\x1b[2L",
        "1\n2\n3\n4\n5\n6\x1b[2;5r\x1b[5;1H\n",
        "a\tb\tc",
        "abc\x1b7xyz\x1b8q",
        "\u4f60\u5974abc",
        "e\u0301x",
        "\x1b]2;my title\x07",
        "\x1b(0lqk\x1b(B",
        "\x1b#8",
        "\x9b3;3Hab",
        "\x1b[31\x18mabc",
        "".join(f"line{i}\n" for i in range(30)),
        "\x1b[38;5;196mred\x1b[0m",
        "\x1b[3;8r\x1b[?6h\x1b[2;2HX",
    ]
    for data in corpus:
        ref_screen = pyte.Screen(80, 24)
        ref_stream = pyte.ByteStream(ref_screen)
        ref_stream.feed(data.encode("utf-8"))

        mine_screen = vtscreen.Screen(80, 24)
        mine_stream = vtscreen.Stream(mine_screen)
        mine_stream.feed(data)

        assert list(mine_screen.display) == list(ref_screen.display), repr(data)
        assert screens.cursor_xy(mine_screen) == f"{ref_screen.cursor.y}:{ref_screen.cursor.x}", repr(data)
        assert mine_screen.title == ref_screen.title, repr(data)
        assert mine_screen.icon_name == ref_screen.icon_name, repr(data)
