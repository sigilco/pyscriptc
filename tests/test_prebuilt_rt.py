"""The prebuilt runtime tier (issue #2291): the cache lookup falls through
cache -> package prebuilt -> compile, and a key the tier serves costs no
compiler invocation."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc import rtcache

ROOT = Path(__file__).resolve().parents[1]


def test_prebuilt_dir_is_inside_the_package() -> None:
    assert rtcache.prebuilt_dir().parent.name == "pyscriptc"


def test_prebuilt_for_misses_an_unknown_key(tmp_path: Path) -> None:
    source = tmp_path / "ps_nosuchunit.c"
    source.write_text("void never(void) {}\n")
    assert rtcache.prebuilt_for(source, tmp_path, ["zig", "cc"], ["-O2"]) is None


def test_prebuilt_for_hits_a_seeded_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Seed the tier with a fake object at the key this exact input spells:
    # the filename IS the manifest, so seeding is writing the object at the
    # cache-filename inside the tier dir.
    source = tmp_path / "ps_seedunit.c"
    source.write_text("void seed(void) {}\n")
    tier = tmp_path / "tier"
    tier.mkdir()
    monkeypatch.setattr(rtcache, "prebuilt_dir", lambda: tier)
    key_name = rtcache.object_path(source, tmp_path, ["zig", "cc"], ["-O2"]).name
    seeded = tier / key_name
    seeded.write_bytes(b"\x7fELF fake")
    assert rtcache.prebuilt_for(source, tmp_path, ["zig", "cc"], ["-O2"]) == seeded
    # a flag change rekeys and misses: content-addressing is honest
    assert rtcache.prebuilt_for(source, tmp_path, ["zig", "cc"], ["-O1"]) is None


@pytest.mark.skipif(os.environ.get("PYSC_PREBUILT_E2E") != "1", reason="slow end-to-end compile probe")
def test_cold_compile_with_tier_writes_no_runtime_objects(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text("def main() -> None:\n    print(1)\n\nmain()\n")
    cache = tmp_path / "rtc"
    cache.mkdir()
    env = {**os.environ, "PYSC_RT_CACHE_DIR": str(cache)}
    comp = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(probe), "--emit", "bin", "-o", str(tmp_path / "out")],
        cwd=ROOT,
        env=env,
        capture_output=True,
        timeout=600,
    )
    assert comp.returncode == 0, comp.stderr.decode()[:300]
    # With the tier populated the compile writes zero runtime objects into a
    # pristine cache: every unit answered out of the package.
    assert list(cache.glob("*.o")) == []
