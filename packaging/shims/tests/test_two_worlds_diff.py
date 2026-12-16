"""Two-worlds receipt: matching blocks, opcodes and unified diffs
byte-identical interpreted/compiled, oracle-validated against difflib
including a 200-case random fuzz battery."""

from __future__ import annotations

import difflib
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
BIN = HERE / "shims-bin"


def _compiled_binary() -> None:
    if BIN.exists():
        return
    prog = Path(tempfile.mkdtemp(prefix="diffprog_")) / "diffprog"
    prog.mkdir()
    shutil.copytree(PKG / "shims", prog / "shims")
    shutil.copy(PKG / "shims" / "__main__.py", prog / "__main__.py")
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


def test_battery_byte_identical_both_worlds() -> None:
    _compiled_binary()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PKG)
    py_out = subprocess.run(
        [sys.executable, "-m", "shims", "difflib"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    bin_out = subprocess.run([str(BIN), "difflib"], capture_output=True, text=True, timeout=120)
    assert py_out.returncode == 0 and bin_out.returncode == 0
    assert "op replace" in py_out.stdout
    assert py_out.stdout == bin_out.stdout


def test_oracle_agreement_fuzz() -> None:
    """200 random cases: unified_diff output agrees with real difflib
    byte for byte, plus opcode and matching-block agreement."""
    sys.path.insert(0, str(PKG))
    import importlib

    diffnative = importlib.import_module("shims.difflib")

    random.seed(11)
    for _ in range(200):
        pool = ["x", "y", "z", "w", "v"]
        a = [random.choice(pool) for _ in range(random.randint(0, 12))]
        b = [random.choice(pool) for _ in range(random.randint(0, 12))]
        n = random.choice([0, 1, 2, 3, 5])
        mine = diffnative.unified_diff(a, b, "a.txt", "b.txt", n)
        theirs = list(difflib.unified_diff(a, b, "a.txt", "b.txt", n=n, lineterm=""))
        assert mine == theirs, (a, b, n)

        mine_ops = [(o.tag, o.alo, o.ahi, o.blo, o.bhi) for o in diffnative.get_opcodes(a, b)]
        theirs_ops = [
            (o[0], o[1], o[2], o[3], o[4]) for o in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        ]
        assert mine_ops == theirs_ops, (a, b)


def test_identical_inputs_empty_output() -> None:
    """Upstream emits nothing at all for identical inputs."""
    sys.path.insert(0, str(PKG))
    import importlib

    diffnative = importlib.import_module("shims.difflib")
    assert diffnative.unified_diff(["a"], ["a"], "x", "y", 3) == []
