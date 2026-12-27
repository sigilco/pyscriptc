"""The island runtime pack and the `--embed-python` seam.

The default link must not change: with no mode set (or `host`, the resolved
`auto` on a normal interpreter) the island binary links the host libpython
exactly as before, byte for byte. The bundle link is tested against a fake
pack tree; the real fetch is network-dependent and only runs when
`PYSC_EMBED_POC_PREFIX` points at a python-build-standalone `install/` tree
(see `.agents/docs/release/embed-runtime.md`).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from pyscriptc import embed

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "scripts" / "engine_manifest.py"
VERSION = sysconfig.get_config_var("VERSION") or "3.14"
LOCK = ROOT / "packaging" / "runtime.lock.toml"

ISLAND_SRC = """import fractions

def main() -> None:
    f = fractions.Fraction(3, 4)
    s: str = str(f + fractions.Fraction(1, 6))
    print(s)

if __name__ == "__main__":
    main()
"""


def _fake_pack(tmp_path: Path) -> Path:
    """A minimal unpacked pack: include/, lib/libpython, lib/pythonX.Y/."""
    (tmp_path / "include" / f"python{VERSION}").mkdir(parents=True)
    libdir = tmp_path / "lib"
    libdir.mkdir()
    if sys.platform == "darwin":
        (libdir / f"libpython{VERSION}.dylib").write_bytes(b"")
    else:
        (libdir / f"libpython{VERSION}.so.1.0").write_bytes(b"")
        os.symlink(f"libpython{VERSION}.so.1.0", libdir / f"libpython{VERSION}.so")
    stdlib = libdir / f"python{VERSION}"
    stdlib.mkdir()
    (stdlib / "os.py").write_text("", encoding="utf-8")
    (stdlib / "lib-dynload").mkdir()
    return tmp_path


def test_bundle_target_gate_names_the_linux_runtime_floor() -> None:
    from pyscriptc import bundletarget
    from pyscriptc.emit.llvm._driver import LINUX_X86_64_BUNDLE_GLIBC_FLOOR, _bundle_target_matches_linux_x86_64

    locked = bundletarget.target_from_lock(embed.read_lock(), "linux-x86_64")
    assert locked.libc_floor == LINUX_X86_64_BUNDLE_GLIBC_FLOOR
    assert _bundle_target_matches_linux_x86_64("x86_64-linux-gnu", "2.17", "linux-x86_64")
    assert _bundle_target_matches_linux_x86_64("x86_64-linux-gnu.2.17", "2.17", "linux-x86_64")
    assert _bundle_target_matches_linux_x86_64("x86_64-linux-gnu.2.35", "2.17", "linux-x86_64")
    assert not _bundle_target_matches_linux_x86_64("x86_64-linux-gnu.2.4", "2.17", "linux-x86_64")
    assert not _bundle_target_matches_linux_x86_64("x86_64-linux-musl", "2.17", "linux-x86_64")
    assert not _bundle_target_matches_linux_x86_64("aarch64-linux-gnu.2.17", "2.17", "linux-x86_64")
    assert not _bundle_target_matches_linux_x86_64("x86_64-linux-gnu.2.17", "2.17", "macos-arm64")


def test_lock_pins_the_two_slice_platforms() -> None:
    data = embed.read_lock(LOCK)
    assert data["schema"] == 1
    assert data["cpython"].startswith("3.14.")
    platforms = set(data["runtime"][data["cpython"]])
    assert {"macos-arm64", "linux-x86_64"} <= platforms


def test_lock_pack_resolves_by_platform() -> None:
    pack = embed.lock_pack("macos-arm64", path=LOCK)
    assert pack.platform == "macos-arm64"
    assert pack.pack_id.startswith("cp314")
    assert pack.asset_url.startswith("https://github.com/astral-sh/python-build-standalone/releases/download/")
    assert len(pack.sha256) == 64


def test_lock_pack_refuses_an_unlocked_platform() -> None:
    with pytest.raises(embed.EmbedError, match="no runtime pack"):
        embed.lock_pack("windows-x86_64", path=LOCK)


def test_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    blob = tmp_path / "asset.bin"
    blob.write_bytes(b"a flipped byte")
    with pytest.raises(embed.EmbedError, match="sha256 mismatch"):
        embed.verify_sha256(blob, "0" * 64)


def test_bundle_link_flags_use_the_relative_rpath(tmp_path: Path) -> None:
    pack = _fake_pack(tmp_path)
    include, flags = embed.link_flags(pack, VERSION)
    assert include == str(pack / "include" / f"python{VERSION}")
    assert not any(flag.startswith("-L") for flag in flags)
    assert any(str(pack / "lib") in flag for flag in flags)
    rpaths = [flag for flag in flags if flag.startswith("-Wl,-rpath,")]
    assert rpaths and all("/../lib" in flag for flag in rpaths)
    assert all("$" not in flag or "$ORIGIN" in flag for flag in flags)


def test_bundle_link_flags_carry_the_elf_extras(tmp_path: Path) -> None:
    pack = _fake_pack(tmp_path)
    _, flags = embed.link_flags(pack, VERSION)
    if sys.platform != "darwin":
        for extra in ("-ldl", "-lm", "-lpthread", "-lutil"):
            assert extra in flags
    else:
        # macOS gets those from the system; the line carries no -l extras.
        assert not any(flag in flags for flag in ("-ldl", "-lpthread", "-lutil"))


def test_resolve_mode_auto_picks_host_on_a_usable_interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_RUNTIME_DIR", raising=False)
    assert embed.resolve_mode(None) in ("host", "bundle")
    assert embed.resolve_mode("host") == "host"
    assert embed.resolve_mode("bundle") == "bundle"
    assert embed.resolve_mode("auto") == ("host" if embed.host_has_shared_libpython() else "bundle")


def test_resolve_mode_refuses_an_unknown_mode() -> None:
    with pytest.raises(embed.EmbedError, match="--embed-python"):
        embed.resolve_mode("static")


def test_host_has_shared_libpython_here() -> None:
    # A dev checkout or a wheel venv has one; the assertion documents which
    # side of `auto` this interpreter is on rather than which it should be.
    assert isinstance(embed.host_has_shared_libpython(), bool)


def test_pysc_runtime_dir_is_used_as_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pack_tree = _fake_pack(tmp_path)
    monkeypatch.setenv("PYSC_RUNTIME_DIR", str(pack_tree))
    pack = embed.lock_pack("macos-arm64", path=LOCK)
    assert embed.pack_dir(pack) == pack_tree
    assert embed.pack_is_ready(pack)
    # fetch is a no-op against the override and never touches the network
    assert embed.fetch(pack) == pack_tree


def test_pysc_runtime_dir_missing_pack_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PYSC_RUNTIME_DIR", str(empty))
    pack = embed.lock_pack("macos-arm64", path=LOCK)
    with pytest.raises(embed.EmbedError, match="PYSC_RUNTIME_DIR"):
        embed.fetch(pack)


def test_stage_bundle_writes_bin_and_lib(tmp_path: Path) -> None:
    pack = _fake_pack(tmp_path / "pack")
    (tmp_path / "work").mkdir()
    binary = tmp_path / "work" / "prog"
    binary.write_bytes(b"\xcf\xfa\xed\xfe")
    staged = embed.stage_bundle(tmp_path / "work" / "prog", pack, VERSION, binary)
    assert staged == tmp_path / "work" / "prog" / "bin" / "prog"
    assert staged.is_file()
    libs = list((tmp_path / "work" / "prog" / "lib").glob(f"libpython{VERSION}*"))
    assert libs
    # Issue #659: the stdlib travels as a zip of .pyc bodies plus the
    # lib-dynload landmark, never as the unpacked tree.
    assert (tmp_path / "work" / "prog" / "lib" / f"python{VERSION.replace('.', '')}.zip").is_file()
    assert (tmp_path / "work" / "prog" / "lib" / f"python{VERSION}" / "lib-dynload").is_dir()
    assert not (tmp_path / "work" / "prog" / "lib" / f"python{VERSION}" / "os.py").exists()


@pytest.mark.skipif(sys.platform == "darwin", reason="the Linux pack ships a symlink family")
def test_stage_bundle_keeps_the_libpython_symlink_a_link(tmp_path: Path) -> None:
    """Issue #885: the unversioned libpython name stays a symlink.

    Copying it dereferenced the 32 MB library into a second full copy in
    every bundle, which is what pushed the bundle over the size gate.
    """
    pack = _fake_pack(tmp_path / "pack")
    (tmp_path / "work").mkdir()
    binary = tmp_path / "work" / "prog"
    binary.write_bytes(b"\xcf\xfa\xed\xfe")
    embed.stage_bundle(binary, pack, VERSION, binary)
    lib_dir = tmp_path / "work" / "prog" / "lib"
    link = lib_dir / f"libpython{VERSION}.so"
    real = lib_dir / f"libpython{VERSION}.so.1.0"
    assert link.is_symlink()
    assert link.readlink() == Path(f"libpython{VERSION}.so.1.0")
    assert real.is_file() and not real.is_symlink()
    # The link must stay relative: an absolute target would break the
    # relocation the bundle exists for.
    assert not link.readlink().is_absolute()


def test_stage_bundle_writes_share_licenses(tmp_path: Path) -> None:
    """Issue #709: a bundle output carries the license texts in share/licenses/."""
    pack = _fake_pack(tmp_path / "pack")
    cpython_text = pack / "lib" / f"python{VERSION}" / "LICENSE.txt"
    cpython_text.write_text("PSF license text", encoding="utf-8")
    (tmp_path / "work").mkdir()
    binary = tmp_path / "work" / "prog"
    binary.write_bytes(b"\xcf\xfa\xed\xfe")
    embed.stage_bundle(binary, pack, VERSION, binary)
    out = tmp_path / "work" / "prog"
    licenses_dir = out / "share" / "licenses"
    assert licenses_dir.is_dir()
    # The bundled runtime's own text, copied from the pack.
    staged_cpython = licenses_dir / "LICENSE.cpython.txt"
    assert staged_cpython.read_text(encoding="utf-8") == "PSF license text"
    # The vendored third-party texts and the notice rollup.
    assert (licenses_dir / "LICENSE.expat.txt").is_file()
    assert (licenses_dir / "LICENSE.openssl-3.txt").is_file()
    notice = licenses_dir / "NOTICE"
    assert notice.is_file()
    assert "Third-party components compiled into the bundled libpython" in notice.read_text(encoding="utf-8")


def test_stage_bundle_licenses_follow_site_packages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A bundled distribution's dist-info licenses land under share/licenses/."""
    pack = _fake_pack(tmp_path / "pack")
    (tmp_path / "work").mkdir()
    binary = tmp_path / "work" / "prog"
    binary.write_bytes(b"\xcf\xfa\xed\xfe")

    def fake_stage(lib_dir: Path, version: str, roots: list[str], exclude=()) -> list[str]:
        dist_info = lib_dir / f"python{version}" / "site-packages" / "example_dist-1.0.dist-info"
        (dist_info / "licenses").mkdir(parents=True)
        (dist_info / "licenses" / "LICENSE.txt").write_text("example license", encoding="utf-8")
        return ["example-dist"]

    monkeypatch.setattr(embed.sitedeps, "stage_site_packages", fake_stage)
    embed.stage_bundle(binary, pack, VERSION, binary, dependency_roots=["example"])
    staged = tmp_path / "work" / "prog" / "share" / "licenses" / "example_dist-1.0" / "LICENSE.txt"
    assert staged.read_text(encoding="utf-8") == "example license"


def test_stage_bundle_bytecompiles_the_dependency_payload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #2408: staged pure-Python dependencies ship `__pycache__` bytecode.

    A relocated or read-only bundle cannot cache bytecode at runtime, so an
    uncompiled payload recompiles on every cold start; the staged tree must
    carry the compiled form beside its sources instead.
    """
    pack = _fake_pack(tmp_path / "pack")
    (tmp_path / "work").mkdir()
    binary = tmp_path / "work" / "prog"
    binary.write_bytes(b"\xcf\xfa\xed\xfe")

    def fake_stage(lib_dir: Path, version: str, roots: list[str], exclude=()) -> list[str]:
        package = lib_dir / f"python{version}" / "site-packages" / "example_dist"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
        (package / "core.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
        return ["example-dist"]

    monkeypatch.setattr(embed.sitedeps, "stage_site_packages", fake_stage)
    embed.stage_bundle(binary, pack, VERSION, binary, dependency_roots=["example"])
    site_packages = tmp_path / "work" / "prog" / "lib" / f"python{VERSION}" / "site-packages"
    cache = site_packages / "example_dist" / "__pycache__"
    assert cache.is_dir()
    names = {entry.name for entry in cache.iterdir()}
    assert any(name.startswith("__init__.cpython-") and name.endswith(".pyc") for name in names)
    assert any(name.startswith("core.cpython-") and name.endswith(".pyc") for name in names)
    # The sources stay shipped beside the bytecode: `.pyc` validation is
    # mtime/size-based against them, so dropping them would go stale unseen.
    assert (site_packages / "example_dist" / "__init__.py").is_file()
    # Bytecode must not import the payload: a module that does not compile
    # warns but does not fail the bundle.
    assert embed.bytecompile_site_packages(site_packages) == 2


def test_bytecompile_site_packages_warns_without_failing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A module the packaging interpreter cannot compile is left for the runtime."""
    package = tmp_path / "site-packages" / "broken_dist"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("VALID = 1\n", encoding="utf-8")
    (package / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    assert embed.bytecompile_site_packages(tmp_path / "site-packages") == 2
    assert "did not byte-compile" in capsys.readouterr().err
    assert embed.bytecompile_site_packages(tmp_path / "missing") == 0


def test_default_island_link_is_the_host_libpython(tmp_path: Path) -> None:
    src = tmp_path / "prog.py"
    src.write_text(ISLAND_SRC, encoding="utf-8")
    (tmp_path / "pyscriptc.toml").write_text('[imports]\nfractions = "island"\n', encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "PYSC_RUNTIME_DIR"}
    # Issue #1247: the default (auto -> host) island link now trips the
    # post-link audit; `--embed-python=host` keeps the deliberate host
    # link the way through.
    done = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", "--fallback=cpython", str(src), "--emit", "bin", "-o", "prog"]
        + ["--embed-python=host", "--debug-dir", "dbg"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    link = (tmp_path / "dbg" / "cc.sh").read_text(encoding="utf-8").splitlines()[-1]
    assert f"-lpython{VERSION}" in link
    assert "@executable_path" not in link and "$ORIGIN" not in link


def _probe(reference: list[str], tmp_path: Path) -> dict:
    ref = tmp_path / "ref.json"
    ref.write_text(json.dumps(reference), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(MANIFEST), "probe", "--reference", str(ref)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_probe_describes_this_engine(tmp_path: Path) -> None:
    manifest = _probe(["json", "os", "no_such_stdlib_module_xyz"], tmp_path)
    assert manifest["schema"] == 1
    assert manifest["engine"]["name"] == "cpython"
    assert manifest["engine"]["language_level"] == "{}.{}".format(*sys.version_info[:2])
    assert "json" in manifest["stdlib"]["available"]
    assert manifest["stdlib"]["missing"] == ["no_such_stdlib_module_xyz"]
    assert manifest["features"]["walrus_pep572"] is True


def test_check_reports_imports_the_engine_lacks(tmp_path: Path) -> None:
    manifest = tmp_path / "m.json"
    manifest.write_text(
        json.dumps(
            {
                "schema": 1,
                "engine": {"name": "pypy", "version": "3.11.17"},
                "stdlib": {"available": ["json"], "missing": ["annotationlib"]},
                "features": {},
            }
        ),
        encoding="utf-8",
    )
    prog = tmp_path / "p.py"
    prog.write_text("import json\nimport annotationlib\nimport requests\n", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(MANIFEST), "check", str(manifest), str(prog)], capture_output=True, text=True, timeout=60
    )
    assert done.returncode == 1
    assert "p.py:2: `annotationlib` is not available on pypy 3.11.17" in done.stdout
    assert "json" not in done.stdout and "requests" not in done.stdout


@pytest.mark.skipif(not os.environ.get("PYSC_EMBED_POC_PREFIX"), reason="needs a python-build-standalone install/ tree")
def test_bundle_runs_without_system_python(tmp_path: Path) -> None:
    src = tmp_path / "prog.py"
    src.write_text(ISLAND_SRC, encoding="utf-8")
    (tmp_path / "pyscriptc.toml").write_text('[imports]\nfractions = "island"\n', encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            "--fallback=cpython",
            "--embed-python=bundle",
            str(src),
            "--emit",
            "bin",
            "-o",
            "bundle/prog",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYSC_RUNTIME_DIR": os.environ["PYSC_EMBED_POC_PREFIX"]},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    # An empty environment: no PATH, no PYTHONHOME, no VIRTUAL_ENV.
    run = subprocess.run(
        [str(tmp_path / "bundle" / "prog" / "bin" / "prog")], env={}, capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout == "11/12\n"


@pytest.mark.skipif(not os.environ.get("PYSC_EMBED_POC_PREFIX"), reason="needs a python-build-standalone install/ tree")
def test_bundle_drops_guarded_native_imports(tmp_path: Path) -> None:
    # Absence-tolerated imports cannot hard-refuse the bundle: the guard
    # encodes exactly the semantics of a missing module. The compile notes
    # the drop and the bundled binary runs with the guard's branch taken.
    src = tmp_path / "prog.py"
    src.write_text(
        "try:\n"
        "    import mypy\n"
        "except ImportError:\n"
        "    mypy = None\n"
        "\n"
        "try:\n"
        "    import definitely_absent_xyz\n"
        "except ImportError:\n"
        "    definitely_absent_xyz = None\n"
        "\n"
        "def main() -> None:\n"
        "    print('guarded', mypy is None or mypy is not None)\n"
        "\n"
        "main()\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            "--fallback=cpython",
            "--embed-python=bundle",
            str(src),
            "--emit",
            "bin",
            "-o",
            "bundle/prog",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYSC_RUNTIME_DIR": os.environ["PYSC_EMBED_POC_PREFIX"]},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    assert "optional import mypy is not carried in the bundle" in done.stderr
    assert "PS4302" not in done.stderr
    run = subprocess.run(
        [str(tmp_path / "bundle" / "prog" / "bin" / "prog")], env={}, capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout == "guarded True\n"


@pytest.mark.skipif(not os.environ.get("PYSC_EMBED_POC_PREFIX"), reason="needs a python-build-standalone install/ tree")
def test_legacy_host_dependency_staging_is_marked_in_the_report(tmp_path: Path) -> None:
    # #2527: host-dependent compile outcomes stay loud in the machine report.
    closure = tmp_path / "closure"
    closure.mkdir()
    (closure / "__main__.py").write_text("import iniconfig\nprint('never')\n", encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            "--force-island",
            "--skip-check",
            "--embed-python=bundle",
            str(closure),
            "--emit",
            "bin",
            "-o",
            "bundle/prog",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYSC_RUNTIME_DIR": os.environ["PYSC_EMBED_POC_PREFIX"]},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    assert "legacy path" in done.stderr
    report = json.loads((tmp_path / "bundle" / "prog.report.json").read_text(encoding="utf-8"))
    assert report["hostDependencyStaging"] == "host-site-packages"
    assert (tmp_path / "bundle" / "prog" / "lib" / f"python{VERSION}" / "site-packages" / "iniconfig").is_dir()


@pytest.mark.skipif(not os.environ.get("PYSC_EMBED_POC_PREFIX"), reason="needs a python-build-standalone install/ tree")
def test_no_host_deps_leaves_native_imports_out_of_a_vendored_closure(tmp_path: Path) -> None:
    # #2527: a fully vendored closure must compile reproducibly even when
    # the compiler host happens to carry a native-backed distribution. The
    # import is then absent at runtime, exactly as it is in a source
    # environment without that distribution installed.
    closure = tmp_path / "closure"
    closure.mkdir()
    (closure / "__main__.py").write_text("import mypy\nprint('never')\n", encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            "--force-island",
            "--skip-check",
            "--embed-python=bundle",
            "--no-host-deps",
            str(closure),
            "--emit",
            "bin",
            "-o",
            "bundle/prog",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYSC_RUNTIME_DIR": os.environ["PYSC_EMBED_POC_PREFIX"]},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    assert "--no-host-deps leaves mypy out of the bundle" in done.stderr
    report = json.loads((tmp_path / "bundle" / "prog.report.json").read_text(encoding="utf-8"))
    assert report["hostDependencyStaging"] == "disabled"
    assert not (tmp_path / "bundle" / "prog" / "lib" / f"python{VERSION}" / "site-packages" / "mypy").exists()
    run = subprocess.run(
        [str(tmp_path / "bundle" / "prog" / "bin" / "prog")], env={}, capture_output=True, text=True, timeout=60
    )
    assert run.returncode == 1
    assert "ModuleNotFoundError: No module named 'mypy'" in run.stderr


@pytest.mark.skipif(not os.environ.get("PYSC_EMBED_POC_PREFIX"), reason="needs a python-build-standalone install/ tree")
def test_bundle_unguarded_native_import_still_refuses(tmp_path: Path) -> None:
    # The protection the guard-aware split keeps: an unguarded import of a
    # native-backed distribution means the bundle cannot start, so the
    # compile still refuses with PS4302 rather than shipping a dead binary.
    src = tmp_path / "prog.py"
    src.write_text("import mypy\nprint('never')\n", encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            "--fallback=cpython",
            "--embed-python=bundle",
            str(src),
            "--emit",
            "bin",
            "-o",
            "bundle/prog",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYSC_RUNTIME_DIR": os.environ["PYSC_EMBED_POC_PREFIX"]},
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode != 0
    assert "PS4302" in done.stderr


def test_run_refuses_bundle_mode(tmp_path: Path) -> None:
    src = tmp_path / "p.py"
    src.write_text("print(1)\n", encoding="utf-8")
    done = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "run", "--embed-python=bundle", str(src)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1
    assert "run cache" in done.stderr


def test_run_plain_script_when_auto_resolves_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """Issue #1145: a program with no island references never links libpython,
    so an auto-resolved bundle must not turn the run output into a directory."""
    from pyscriptc import cli

    monkeypatch.setattr(embed, "host_has_shared_libpython", lambda: False)
    if embed.resolve_mode("auto") != "bundle":
        pytest.skip("no locked runtime pack for this host platform")
    pack = _fake_pack(tmp_path / "pack")
    monkeypatch.setenv("PYSC_RUNTIME_DIR", str(pack))
    monkeypatch.setenv("PYSC_CACHE_DIR", str(tmp_path / "cache"))
    src = tmp_path / "prog.py"
    src.write_text("print('hello')\n", encoding="utf-8")
    assert cli.main(["run", str(src), "--skip-check"]) == 0
    assert "hello" in capfd.readouterr().out
    binaries = list((tmp_path / "cache" / "bin").glob("*/prog"))
    assert binaries and all(path.is_file() for path in binaries)
    # The warm run must hit the cache: the stored entry is the binary file.
    assert cli.main(["run", str(src), "--skip-check"]) == 0
    assert "hello" in capfd.readouterr().out


def test_config_island_embed_key(tmp_path: Path) -> None:
    from pyscriptc.config import ConfigError, load_config

    (tmp_path / "pyscriptc.toml").write_text('[pyscriptc.island]\nembed = "bundle"\n', encoding="utf-8")
    config = load_config(tmp_path)
    assert config.island_embed() == "bundle"
    (tmp_path / "pyscriptc.toml").write_text('[pyscriptc.island]\nembed = "static"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="embed"):
        load_config(tmp_path).island_embed()
    (tmp_path / "pyscriptc.toml").unlink()
    (tmp_path / "pyproject.toml").write_text('[tool.pyscriptc.island]\nembed = "host"\n', encoding="utf-8")
    assert load_config(tmp_path).island_embed() == "host"
    (tmp_path / "pyproject.toml").write_text("[tool.pyscriptc.island]\nallow_host_libpython = true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown key"):
        load_config(tmp_path)


def test_flag_wins_over_config(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from pyscriptc.config import apply_to_args, load_config

    (tmp_path / "pyscriptc.toml").write_text('[pyscriptc.island]\nembed = "bundle"\n', encoding="utf-8")
    args = SimpleNamespace(embed_python="host")
    apply_to_args(load_config(tmp_path), args)
    assert args.embed_python == "host"
    args = SimpleNamespace(embed_python=None)
    apply_to_args(load_config(tmp_path), args)
    assert args.embed_python == "bundle"


def test_resolve_mode_auto_falls_back_to_host_without_a_locked_pack(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embed, "host_has_shared_libpython", lambda: False)

    def no_pack(*_args: object, **_kwargs: object) -> None:
        raise embed.EmbedError("no runtime pack for linux-arm64")

    monkeypatch.setattr(embed, "lock_pack", no_pack)
    assert embed.resolve_mode("auto") == "host"
    assert embed.resolve_mode("bundle") == "bundle"


def test_windows_host_island_stages_the_exact_python_dlls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pyscriptc.emit.llvm._driver import _stage_windows_libpython

    root = tmp_path / "python-home"
    root.mkdir()
    (root / "python314.dll").write_bytes(b"exact python")
    (root / "python3.dll").write_bytes(b"stable abi")
    output = tmp_path / "bin" / "probe.exe"
    output.parent.mkdir()
    output.write_bytes(b"exe")
    monkeypatch.setattr(sys, "platform", "win32")

    copied = _stage_windows_libpython(output, "314", base_prefix=str(root))

    assert copied == [output.parent / "python314.dll", output.parent / "python3.dll"]
    assert (output.parent / "python314.dll").read_bytes() == b"exact python"
    assert (output.parent / "python3.dll").read_bytes() == b"stable abi"


def test_windows_libpython_staging_is_a_noop_off_windows(tmp_path: Path) -> None:
    from pyscriptc.emit.llvm._driver import _stage_windows_libpython

    output = tmp_path / "probe.exe"
    output.write_bytes(b"exe")
    assert _stage_windows_libpython(output, "314", base_prefix=str(tmp_path)) == []
    assert not (tmp_path / "python314.dll").exists()


def test_windows_libpython_staging_refuses_a_different_existing_dll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyscriptc.emit.llvm._driver import _stage_windows_libpython
    from pyscriptc.errors import IRError

    root = tmp_path / "python-home"
    root.mkdir()
    (root / "python314.dll").write_bytes(b"exact python")
    output = tmp_path / "bin" / "probe.exe"
    output.parent.mkdir()
    output.write_bytes(b"exe")
    (output.parent / "python314.dll").write_bytes(b"someone else's dll")
    monkeypatch.setattr(sys, "platform", "win32")

    with pytest.raises(IRError, match="already exists"):
        _stage_windows_libpython(output, "314", base_prefix=str(root))
    assert (output.parent / "python314.dll").read_bytes() == b"someone else's dll"
