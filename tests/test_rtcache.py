"""Runtime object cache: hit, invalidation, concurrency, bypass."""

from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from pyscriptc import cachetemp, rtcache
from pyscriptc.emit.llvm._driver import gc_sections_link_flag
from pyscriptc.llvm import link_binary

HELLO_LL = Path(__file__).parent / "fixtures" / "hello.ll"

pytestmark = pytest.mark.skipif(shutil.which("clang") is None, reason="needs clang")


@pytest.fixture
def cache(tmp_path, monkeypatch):
    root = tmp_path / "rt"
    monkeypatch.setenv("PYSC_RT_CACHE_DIR", str(root))
    monkeypatch.delenv("PYSC_NO_RT_CACHE", raising=False)
    return root


def _ll(tmp_path: Path) -> Path:
    ll = tmp_path / "m.ll"
    ll.write_text(
        "define i32 @main() {\n  ret i32 0\n}\n",
        encoding="utf-8",
    )
    return ll


def _link(tmp_path: Path, name: str = "a") -> list[list[str]]:
    record: list[list[str]] = []
    link_binary(_ll(tmp_path), tmp_path / name, record=record)
    return record


def test_cold_then_warm_hit(tmp_path, cache):
    cold = _link(tmp_path)
    assert "miss=0" not in cold[0][1]
    objs = sorted(cache.glob("*.o"))
    assert objs and not list(cache.glob("*.tmp"))
    stamps = {o: o.stat().st_mtime_ns for o in objs}
    warm = _link(tmp_path, "b")
    assert "miss=0" in warm[0][1]
    assert {o: o.stat().st_mtime_ns for o in cache.glob("*.o")} == stamps
    assert len(warm) < len(cold)


def test_link_uses_function_sections_and_gc(tmp_path, cache):
    record = _link(tmp_path)
    compiles = [argv for argv in record[1:] if "-c" in argv]
    links = [argv for argv in record[1:] if "-c" not in argv and argv[0] != "#"]
    assert compiles
    assert all("-ffunction-sections" in argv for argv in compiles)
    assert links
    assert any("-Wl,--gc-sections" in argv or "-Wl,-dead_strip" in argv for argv in links)


def test_gc_sections_flag_matches_macho_and_other_linkers() -> None:
    assert gc_sections_link_flag("aarch64-macos") == "-Wl,-dead_strip"
    assert gc_sections_link_flag("aarch64-apple-ios") == "-Wl,-dead_strip"
    assert gc_sections_link_flag("x86_64-linux-musl") == "-Wl,--gc-sections"
    assert gc_sections_link_flag("wasm32-wasi-musl") == "-Wl,--gc-sections"


def test_invalidation_on_source_change(tmp_path, cache):
    runtime = Path(rtcache.__file__).parent / "runtime"
    src = runtime / "ps_argv.c"
    first = rtcache.object_path(src, runtime, ["clang"], ["-O2"])
    assert first == rtcache.object_path(src, runtime, ["clang"], ["-O2"])
    assert first != rtcache.object_path(src, runtime, ["clang"], ["-O0"])
    assert first != rtcache.object_path(src, runtime, ["clang"], ["-O2", "-target", "x"])
    copy = tmp_path / "rt2"
    shutil.copytree(runtime, copy)
    same = rtcache.object_path(copy / "ps_argv.c", copy, ["clang"], ["-O2"])
    assert same == first
    (copy / "ps_argv.c").write_text((copy / "ps_argv.c").read_text() + "\n/* x */\n")
    assert rtcache.object_path(copy / "ps_argv.c", copy, ["clang"], ["-O2"]) != first
    other = tmp_path / "rt3"
    shutil.copytree(runtime, other)
    (other / "ps_rt.h").write_text((other / "ps_rt.h").read_text() + "\n/* x */\n")
    assert rtcache.object_path(other / "ps_argv.c", other, ["clang"], ["-O2"]) != first


def test_bypass(tmp_path, cache, monkeypatch):
    monkeypatch.setenv("PYSC_NO_RT_CACHE", "1")
    record = _link(tmp_path)
    assert record[0][1].startswith("rtcache off")
    assert not cache.exists() or not list(cache.glob("*.o"))
    assert (tmp_path / "a").exists()


def test_concurrent_links(tmp_path, cache):
    errors: list[BaseException] = []

    def work(i: int) -> None:
        try:
            d = tmp_path / f"w{i}"
            d.mkdir()
            _link(d)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert not list(cache.glob("*.tmp"))
    assert all(o.stat().st_size > 0 for o in cache.glob("*.o"))


def test_stats(cache):
    assert rtcache.stats()["enabled"] is True
    assert rtcache.stats()["dir"] == str(cache)


def test_prepare_sweeps_stale_temps(cache):
    """A killed compile's temp object is swept on the next cache open (issue #1431)."""
    stale = cache / ".ps_argv.4242.o.tmp"
    fresh = cache / ".ps_rt.4243.o.tmp"
    not_temp = cache / "ps_argv-deadbeef.o"
    cache.mkdir(parents=True)
    for path in (stale, fresh, not_temp):
        path.write_bytes(b"")
    old = time.time() - rtcache.STALE_TEMP_AGE_S - 60
    os.utime(stale, (old, old))

    assert rtcache.prepare() is True
    assert not stale.exists(), "the stale temp of a killed compile must be swept"
    assert fresh.exists(), "a temp a live compile may still be writing stays"
    assert not_temp.exists(), "real cache entries are never touched"


def test_sweep_stale_temps_counts_removed(cache):
    cache.mkdir(parents=True)
    paths = []
    for i in range(3):
        p = cache / f".m{i}.1.o.tmp"
        p.write_bytes(b"")
        old = time.time() - rtcache.STALE_TEMP_AGE_S - 1
        os.utime(p, (old, old))
        paths.append(p)
    assert rtcache.sweep_stale_temps() == 3
    assert not any(p.exists() for p in paths)
    assert rtcache.sweep_stale_temps() == 0


def test_sweep_stale_temps_missing_dir(tmp_path):
    assert cachetemp.sweep_stale_temps(tmp_path / "nope", ".o.tmp") == 0
