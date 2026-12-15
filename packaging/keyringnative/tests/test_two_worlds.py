"""Two-worlds receipt: the keyring verbs byte-identical interpreted/compiled."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
BIN = HERE / "keyringnative-bin"


def _run(args: list[str], env_extra: dict[str, str]) -> str:
    env = dict(os.environ)
    env.update(env_extra)
    out = subprocess.run(args, capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    return out.stdout


def _interpreted(store: str, extra: dict[str, str] | None = None) -> str:
    env = {"PYTHONPATH": str(PKG), "KEYRINGNATIVE_STORE": store}
    if extra:
        env.update(extra)
    return _run([sys.executable, "-m", "keyringnative"], env)


def _compiled(store: str, extra: dict[str, str] | None = None) -> str:
    if not BIN.exists():
        import shutil
        import tempfile

        prog = Path(tempfile.mkdtemp(prefix="krprog_")) / "keyringprog"
        prog.mkdir()
        shutil.copytree(PKG / "keyringnative", prog / "keyringnative")
        shutil.copy(PKG / "keyringnative" / "__main__.py", prog / "__main__.py")
        subprocess.run(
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
            check=True,
            capture_output=True,
            timeout=900,
        )
    env = {"KEYRINGNATIVE_STORE": store}
    if extra:
        env.update(extra)
    return _run([str(BIN)], env)


def test_interpreted_verbs() -> None:
    out = _interpreted(str(HERE / "store-py"))
    assert "get: pypi-secret-1" in out
    assert "cred: __token__ pypi-secret-1" in out
    assert "rotated: pypi-secret-2" in out
    assert "after-delete: none" in out
    assert "env-override: unset" in out
    assert "env-get: None" in out


def test_compiled_byte_identical() -> None:
    py_out = _interpreted(str(HERE / "store-a"))
    bin_out = _compiled(str(HERE / "store-b"))
    assert py_out == bin_out


def test_env_override_both_worlds() -> None:
    extra = {"KEYRINGNATIVE_PASSWORD_ENVSVC": "injected-token"}
    py_out = _interpreted(str(HERE / "store-c"), extra)
    bin_out = _compiled(str(HERE / "store-d"), extra)
    assert "env-override: set" in py_out
    assert "env-get: injected-token" in py_out
    assert py_out == bin_out


def test_store_file_permissions() -> None:
    store = str(HERE / "store-perm")
    _interpreted(store)
    mode = os.stat(store).st_mode & 0o777
    assert mode == 0o600, oct(mode)
