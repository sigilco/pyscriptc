# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the native driver cache spike (drivercache.py).

The end-to-end build is covered by the self-compile receipt; these tests
pin the cache mechanics: keying, locking, negative sentinels, and the
opt-in gate on the re-exec path."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pyscriptc.drivercache import (
    _lockdir,
    _negative_sentinel,
    driver_key,
    driver_path,
    maybe_reexec,
)


@pytest.fixture()
def cache_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("PYSC_DRIVER_CACHE_DIR", str(tmp_path))
    return tmp_path


def test_key_is_stable_and_versioned(cache_root: Path) -> None:
    key1 = driver_key()
    key2 = driver_key()
    assert key1 == key2
    assert len(key1) == 16
    assert key1.isalnum()


def test_driver_path_lives_under_key(cache_root: Path) -> None:
    key = driver_key()
    path = driver_path(key)
    assert path.parent.name == key
    assert path.name == "psc-self"


def test_reexec_noop_without_optin(cache_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_NATIVE_DRIVER", raising=False)
    monkeypatch.delenv("PYSC_DRIVER_SELF", raising=False)
    # Returns without exec and without spawning: no cache artifacts appear.
    maybe_reexec()
    assert list(cache_root.iterdir()) == []


def test_reexec_noop_when_guarded(cache_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_NATIVE_DRIVER", "1")
    monkeypatch.setenv("PYSC_DRIVER_SELF", "1")
    maybe_reexec()
    assert list(cache_root.iterdir()) == []


def test_reexec_spawns_nothing_when_negative_sentinel(cache_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_NATIVE_DRIVER", "1")
    monkeypatch.delenv("PYSC_DRIVER_SELF", raising=False)
    key = driver_key()
    _negative_sentinel(key).parent.mkdir(parents=True, exist_ok=True)
    _negative_sentinel(key).write_text("boom", encoding="utf-8")

    spawned: list[list[str]] = []

    class FakePopen:
        def __init__(self, argv: list[str], **kwargs: object) -> None:
            spawned.append(argv)

    monkeypatch.setattr("pyscriptc.drivercache.subprocess.Popen", FakePopen)
    maybe_reexec()
    assert spawned == []


def test_reexec_spawns_builder_when_missing(cache_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_NATIVE_DRIVER", "1")
    monkeypatch.delenv("PYSC_DRIVER_SELF", raising=False)
    key = driver_key()

    spawned: list[list[str]] = []

    class FakePopen:
        def __init__(self, argv: list[str], **kwargs: object) -> None:
            spawned.append(list(argv))

    monkeypatch.setattr("pyscriptc.drivercache.subprocess.Popen", FakePopen)
    maybe_reexec()
    assert len(spawned) == 1
    argv = spawned[0]
    assert argv[0] == sys.executable
    assert argv[1:3] == ["-m", "pyscriptc.drivercache"]
    assert argv[3] == "--build"
    assert argv[4] == key


def test_reexec_skips_spawn_when_lock_held(cache_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_NATIVE_DRIVER", "1")
    monkeypatch.delenv("PYSC_DRIVER_SELF", raising=False)
    key = driver_key()
    _lockdir(key).mkdir(parents=True)

    spawned: list[list[str]] = []

    class FakePopen:
        def __init__(self, argv: list[str], **kwargs: object) -> None:
            spawned.append(argv)

    monkeypatch.setattr("pyscriptc.drivercache.subprocess.Popen", FakePopen)
    maybe_reexec()
    assert spawned == []
