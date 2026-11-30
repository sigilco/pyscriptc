# SPDX-License-Identifier: Apache-2.0
"""The runtime lock ships inside the wheel, so a clean install needs no checkout.

`embed.lock_path()` looks for the lock in the installed package first
(`pyscriptc/runtime.lock.toml`, package data in pyproject.toml). The source copy
under `packaging/` stays the release source of truth; the packaged copy must match
it byte for byte, and a test here fails on drift.
"""

from __future__ import annotations

import importlib.resources
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from pyscriptc import embed

ROOT = Path(__file__).resolve().parents[1]
RELEASE_LOCK = ROOT / "packaging" / "runtime.lock.toml"
PACKAGED_LOCK = ROOT / "src" / "pyscriptc" / "runtime.lock.toml"


def test_packaged_lock_matches_the_release_lock() -> None:
    assert PACKAGED_LOCK.read_bytes() == RELEASE_LOCK.read_bytes(), (
        "src/pyscriptc/runtime.lock.toml drifted from packaging/runtime.lock.toml; "
        "copy the release lock over the packaged one in the same change"
    )


def _fake_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_lock: bool) -> Path:
    """An installed-looking tree: `site/pyscriptc/` with no `packaging/` beside it."""
    site = tmp_path / "site-packages"
    package = site / "pyscriptc"
    package.mkdir(parents=True)
    if with_lock:
        shutil.copyfile(PACKAGED_LOCK, package / "runtime.lock.toml")
    monkeypatch.setattr(importlib.resources, "files", lambda name: package)
    return package


def test_lock_path_finds_the_packaged_lock_without_a_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _fake_install(tmp_path, monkeypatch, with_lock=True)
    assert not (package.parent / "packaging").exists()
    assert embed.lock_path() == package / "runtime.lock.toml"
    lock = embed.read_lock()
    assert lock["cpython"] == "3.14.9"
    pack = embed.lock_pack("linux-x86_64")
    assert pack.cpython == "3.14.9"


def test_missing_lock_error_names_the_packaged_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _fake_install(tmp_path, monkeypatch, with_lock=False)
    assert embed.lock_path() == package / "runtime.lock.toml"
    with pytest.raises(embed.EmbedError) as info:
        embed.read_lock()
    message = str(info.value)
    assert "runtime lock file not found" in message
    assert str(package / "runtime.lock.toml") in message
    assert "reinstall" in message


def test_corrupt_packaged_lock_is_refused_explicitly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = _fake_install(tmp_path, monkeypatch, with_lock=False)
    (package / "runtime.lock.toml").write_text("schema = [unclosed\n", encoding="utf-8")
    with pytest.raises(embed.EmbedError, match="invalid runtime lock file"):
        embed.read_lock()


@pytest.mark.slow
def test_built_wheel_carries_the_runtime_lock(tmp_path: Path) -> None:
    """`uv build --wheel` ships the lock at the path `lock_path()` resolves in an install."""
    out = tmp_path / "dist"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out)],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    (wheel,) = out.glob("pyscriptc-*.whl")
    with zipfile.ZipFile(wheel) as archive:
        assert "pyscriptc/runtime.lock.toml" in archive.namelist()
        assert archive.read("pyscriptc/runtime.lock.toml") == RELEASE_LOCK.read_bytes()
