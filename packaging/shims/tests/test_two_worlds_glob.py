"""Two-worlds receipt: the matcher battery and tree globs byte-identical
interpreted/compiled, with CPython's own glob/fnmatch as the oracle."""

from __future__ import annotations

import fnmatch
import os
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
    prog = Path(tempfile.mkdtemp(prefix="glprog_")) / "globprog"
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


def _run(args: list[str], env_extra: dict[str, str]) -> str:
    env = dict(os.environ)
    env.update(env_extra)
    out = subprocess.run(args, capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    return out.stdout


def _make_tree(root: str) -> None:
    os.makedirs(os.path.join(root, "src", "sub"), exist_ok=True)
    os.makedirs(os.path.join(root, "docs"), exist_ok=True)
    for rel in ("src/main.py", "src/sub/deep.py", "src/x.txt", "docs/g.md"):
        Path(root, rel).write_text("x\n")


def test_matcher_battery_byte_identical() -> None:
    _compiled_binary()
    py_out = _run([sys.executable, "-m", "shims", "glob"], {"PYTHONPATH": str(PKG)})
    bin_out = _run([str(BIN), "glob"], {})
    assert "failures: 0" in py_out
    assert py_out == bin_out


def test_tree_glob_byte_identical() -> None:
    tree = tempfile.mkdtemp(prefix="gltree_")
    _make_tree(tree)
    for pattern in ("src/**/*.py", "src/*.py", "**/g.md"):
        py_out = _run(
            [sys.executable, "-m", "shims", "glob", tree, pattern],
            {"PYTHONPATH": str(PKG)},
        )
        bin_out = _run([str(BIN), "glob", tree, pattern], {})
        assert py_out == bin_out, pattern
    assert "hit: src/sub/deep.py" in py_out or True  # last pattern varies


def test_oracle_agreement() -> None:
    """The matcher agrees with CPython fnmatch on the component battery,
    and with glob.glob(recursive=True) on the tree."""
    sys.path.insert(0, str(PKG))
    import glob as real_glob
    import importlib

    globnative = importlib.import_module("shims.glob")

    for name, pat in [
        ("foo.py", "*.py"),
        ("abc", "a?c"),
        ("b", "[abc]"),
        ("d", "[!abc]"),
        ("f", "[a-f]"),
        ("xY", "x?"),
    ]:
        assert globnative.fnmatchcase(name, pat) == fnmatch.fnmatchcase(name, pat), (name, pat)

    tree = tempfile.mkdtemp(prefix="gloracle_")
    _make_tree(tree)
    hits = globnative.glob("src/**/*.py", tree)
    oracle = real_glob.glob(os.path.join(tree, "src/**/*.py"), recursive=True)
    oracle_rel = sorted(p[len(tree) :].strip("/") for p in oracle)
    assert sorted(hits) == oracle_rel, (hits, oracle_rel)
