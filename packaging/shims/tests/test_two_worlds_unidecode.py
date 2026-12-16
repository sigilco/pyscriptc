"""Two-worlds receipt: transliteration byte-identical interpreted/compiled,
oracle-validated against real unidecode across the whole unicode sweep."""

from __future__ import annotations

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
    prog = Path(tempfile.mkdtemp(prefix="uniprog_")) / "uniprog"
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
        [sys.executable, "-m", "shims", "unidecode"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    bin_out = subprocess.run([str(BIN), "unidecode"], capture_output=True, text=True, timeout=120)
    assert py_out.returncode == 0 and bin_out.returncode == 0
    assert "Ellenika" in py_out.stdout
    assert py_out.stdout == bin_out.stdout


def test_compiled_binary_per_probe() -> None:
    """Single-probe argv mode: greek/cyrillic/accents answer identically."""
    _compiled_binary()
    for probe in ("Ελληνικά", "naïve café", "①②③"):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(PKG)
        py_out = subprocess.run(
            [sys.executable, "-m", "shims", "unidecode", probe],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        bin_out = subprocess.run([str(BIN), "unidecode", probe], capture_output=True, text=True, timeout=60)
        assert py_out.stdout == bin_out.stdout, probe


def test_oracle_agreement_unicode_sweep() -> None:
    """3,000 random codepoints agree with real unidecode exactly."""
    sys.path.insert(0, str(PKG))
    import importlib

    uninative = importlib.import_module("shims.unidecode")
    try:
        sys.path.insert(0, "/tmp/realuni")
        import unidecode as real_mod

        real = real_mod.unidecode
    except ImportError:
        import pytest

        pytest.skip("oracle package not installed at /tmp/realuni")

    random.seed(7)
    mismatches = 0
    for _ in range(3000):
        cp = random.randint(0x80, 0x1FBFF)
        if 0xD800 <= cp <= 0xDFFF:
            continue  # surrogates warn upstream; out of the receipt's scope
        ch = chr(cp)
        if uninative.unidecode(ch) != real(ch):
            mismatches += 1
    assert mismatches == 0
    # the readme probe exactly
    assert uninative.unidecode("Æüme") == "AEume"
    assert uninative.unidecode("Ελληνικά") == real("Ελληνικά")
