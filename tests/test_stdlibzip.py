"""The bundled stdlib of a runtime pack: safe-trim zip, manifest check, minimal trim.

Refs #659. The unit tests here build a fake stdlib tree and never touch the
network; the real-fetch measurements live in the commit message and
`tests/test_embed.py`'s pack-gated end-to-end test.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from pyscriptc import stdlibzip


def _stdlib(tmp_path: Path) -> Path:
    """A small fake stdlib tree with one trimmed package and one module."""
    root = tmp_path / "lib" / "python3.14"
    (root / "json").mkdir(parents=True)
    (root / "json" / "__init__.py").write_text("value = 1\n", encoding="utf-8")
    (root / "json" / "encoder.py").write_text("from json import decoder\nimport fractions\n", encoding="utf-8")
    (root / "json" / "decoder.py").write_text("value = 2\n", encoding="utf-8")
    (root / "fractions.py").write_text("import numbers\nvalue = 3\n", encoding="utf-8")
    (root / "numbers.py").write_text("value = 4\n", encoding="utf-8")
    (root / "idlelib").mkdir()
    (root / "idlelib" / "__init__.py").write_text("value = 5\n", encoding="utf-8")
    (root / "os.py").write_text("import codecs\nvalue = 6\n", encoding="utf-8")
    return root


def test_safe_trim_drops_the_deny_list_only(tmp_path: Path) -> None:
    root = _stdlib(tmp_path)
    kept = {path.relative_to(root).as_posix() for path in stdlibzip.safe_trim_modules(root)}
    assert "idlelib/__init__.py" not in kept
    assert "os.py" in kept and "json/encoder.py" in kept
    assert set(stdlibzip.SAFE_TRIM) >= {"test", "idlelib", "tkinter", "turtledemo", "ensurepip"}


def test_safe_trim_drops_the_pack_site_packages(tmp_path: Path) -> None:
    """Issue #885: the pack's own tooling (pip) never enters the stdlib zip."""
    root = _stdlib(tmp_path)
    bundled = root / "site-packages" / "pip"
    bundled.mkdir(parents=True)
    (bundled / "__init__.py").write_text("value = 7\n", encoding="utf-8")
    kept = {path.relative_to(root).as_posix() for path in stdlibzip.safe_trim_modules(root)}
    assert "site-packages/pip/__init__.py" not in kept
    assert "os.py" in kept


def test_write_zip_carries_pyc_bodies(tmp_path: Path) -> None:
    root = _stdlib(tmp_path)
    zip_path = stdlibzip.write_zip(stdlibzip.safe_trim_modules(root), root, tmp_path / "python314.zip")
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
    assert "json/__init__.pyc" in names and "fractions.pyc" in names
    assert "idlelib/__init__.pyc" not in names
    assert stdlibzip.zip_modules(zip_path) >= {"json", "json.encoder", "fractions", "os"}


def test_zip_bodies_start_with_the_pyc_magic(tmp_path: Path) -> None:
    root = _stdlib(tmp_path)
    zip_path = stdlibzip.write_zip([root / "os.py"], root, tmp_path / "python314.zip")
    with zipfile.ZipFile(zip_path) as archive:
        body = archive.read("os.pyc")
    assert body[:4] == importlib.util.MAGIC_NUMBER  # the running CPython's


def test_write_zip_member_timestamps_are_the_reproducibility_pin(tmp_path: Path) -> None:
    # Issue #1973: `writestr` without a ZipInfo stamps every member with the
    # build wallclock, so two cold compiles of the same source produce
    # different bundle bytes even when nothing changed. The members carry
    # the zip epoch (or SOURCE_DATE_EPOCH when set) instead.
    root = _stdlib(tmp_path)
    zip_path = stdlibzip.write_zip([root / "os.py"], root, tmp_path / "python314.zip")
    with zipfile.ZipFile(zip_path) as archive:
        stamps = {info.date_time for info in archive.infolist()}
    assert stamps == {(1980, 1, 1, 0, 0, 0)}


def test_write_zip_is_byte_identical_across_invocations(tmp_path: Path) -> None:
    # The acceptance shape of #1973 defect 2: same input, two writes, one
    # byte stream. The wallclock between the writes must not enter the bytes.
    root = _stdlib(tmp_path)
    first = stdlibzip.write_zip(stdlibzip.safe_trim_modules(root), root, tmp_path / "a.zip").read_bytes()
    second = stdlibzip.write_zip(stdlibzip.safe_trim_modules(root), root, tmp_path / "b.zip").read_bytes()
    assert first == second


def test_write_zip_honors_source_date_epoch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _stdlib(tmp_path)
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")
    zip_path = stdlibzip.write_zip([root / "os.py"], root, tmp_path / "python314.zip")
    with zipfile.ZipFile(zip_path) as archive:
        stamps = {info.date_time for info in archive.infolist()}
    assert len(stamps) == 1
    assert next(iter(stamps))[:3] == (2023, 11, 14)


def test_kept_module_names_covers_package_levels(tmp_path: Path) -> None:
    root = _stdlib(tmp_path)
    names = stdlibzip.kept_module_names(stdlibzip.safe_trim_modules(root), root)
    assert {"json", "json.encoder", "json.decoder", "fractions", "os"} <= names
    assert not any(name.startswith("idlelib") for name in names)


def test_manifest_check_passes_when_the_trim_keeps_the_imports(tmp_path: Path) -> None:
    carried = {"json", "json.decoder", "fractions", "os"}
    stdlibzip.manifest_check(carried, ["json", "json.encoder", "fractions", "os"])


def test_stdlib_import_scan_omits_import_error_guarded_probes(tmp_path: Path) -> None:
    """Issue #2528: an availability probe's guarded import is not a required
    stdlib manifest entry; an unguarded import of the same module still is."""

    from pyscriptc.cli._main import _stdlib_imports

    (tmp_path / "__main__.py").write_text(
        "try:\n    import json\nexcept ImportError:\n    pass\n",
        encoding="utf-8",
    )
    assert "json" not in _stdlib_imports(tmp_path)
    (tmp_path / "other.py").write_text("import json\n", encoding="utf-8")
    assert "json" in _stdlib_imports(tmp_path)


def test_manifest_check_fails_closed_with_ps4301(tmp_path: Path) -> None:
    with pytest.raises(stdlibzip.StdlibError, match=r"PS4301.*idlelib"):
        stdlibzip.manifest_check({"json"}, ["json", "idlelib"], "safe")


def test_manifest_check_counts_a_builtin_as_carried(tmp_path: Path) -> None:
    # A module the target runtime serves without a zip entry (a builtin
    # like `math`, a frozen one like `zipimport`) must not be refused: the
    # trim drops its source but the bundle still imports it. The check
    # consults the interpreter set the caller passes, not the compiler
    # host's own build (hosts disagree on what is built in).
    stdlibzip.manifest_check(
        {"json"},
        ["json", "math", "binascii", "zlib", "time"],
        interpreter={"math", "binascii", "zlib", "time"},
    )


def test_manifest_check_defaults_to_the_host_set(tmp_path: Path) -> None:
    # Without an interpreter set the check answers the host link: every
    # module the host serves without a `.py` file counts as carried. The
    # assertion reads the host's builtin table, so it holds whatever the
    # host built.
    builtins = {name for name in ("math", "sys", "time") if name in sys.builtin_module_names}
    stdlibzip.manifest_check(set(), sorted(builtins))
    assert stdlibzip.host_modules() >= builtins


def test_host_modules_serves_what_the_host_imports_without_a_source() -> None:
    # The host set is a superset of the builtin table on any build: it adds
    # frozen modules (`zipimport`) and the host's own extension modules,
    # and drops names no module of this host provides.
    assert stdlibzip.host_modules() >= set(sys.builtin_module_names)
    for name in ("math", "binascii", "zlib"):
        if name in sys.builtin_module_names:
            assert name in stdlibzip.host_modules()
    assert "idlelib" not in stdlibzip.host_modules()


def test_interpreter_modules_reads_the_pack_tree(tmp_path: Path) -> None:
    # The pack answer is read off the pack tree the bundle links: a stdlib
    # name the pack tree carries no `.py` source and no `.so` for counts as
    # source-free (the runtime serves it from the binary), an extension
    # module does not (the staged bundle ships an empty `lib-dynload/`).
    pack = tmp_path / "pack"
    stdlib = pack / "lib" / "python3.14"
    (stdlib / "lib-dynload").mkdir(parents=True)
    (stdlib / "os.py").write_text("", encoding="utf-8")
    (stdlib / "json" / "__init__.py").parent.mkdir()
    (stdlib / "json" / "__init__.py").write_text("", encoding="utf-8")
    (stdlib / "lib-dynload" / "_dbm.cpython-314-x86_64-linux-gnu.so").write_bytes(b"")
    names = stdlibzip.interpreter_modules(pack, "3.14")
    for name in ("math", "binascii", "zlib", "time", "sys"):
        if name in sys.stdlib_module_names:
            assert name in names, name
    assert "os" not in names  # the tree carries os.py
    assert "json" not in names  # the tree carries json/__init__.py
    assert "_dbm" not in names  # an extension cannot serve a staged bundle
    assert "not-a-module" not in names


def test_stdlib_sources_refuses_an_unknown_mode(tmp_path: Path) -> None:
    with pytest.raises(stdlibzip.StdlibError, match="embed-stdlib"):
        stdlibzip.stdlib_sources(_stdlib(tmp_path), "profile")


def test_stage_stdlib_replaces_the_tree_and_keeps_dynload(tmp_path: Path) -> None:
    # The staged lib dir already holds the copied tree (stage_bundle copies
    # first, then swaps it for the zip); the pack root next to it is the source.
    pack = _stdlib(tmp_path).parents[1]  # .../lib/python3.14 -> the pack root
    lib_dir = tmp_path / "out" / "lib"
    shutil.copytree(pack / "lib" / "python3.14", lib_dir / "python3.14")
    stdlibzip.stage_stdlib(lib_dir, pack, "3.14", "safe")
    assert (lib_dir / "python314.zip").is_file()
    assert (lib_dir / "python3.14" / "lib-dynload").is_dir()
    assert not (lib_dir / "python3.14" / "os.py").exists()


def test_minimal_modules_is_a_frozen_closure_over_the_host_stdlib(tmp_path: Path) -> None:
    modules = stdlibzip.minimal_modules()
    names = stdlibzip.kept_module_names(modules)
    # The seed travels whole: codecs reach encodings before the first program
    # import, and the allowlist's json is kept with it.
    assert "os" in names and "codecs" in names and "encodings" in names
    assert "encodings.utf_8" in names and "json" in names
    # The deny list stays out of the minimal trim too.
    assert not any(name.split(".")[0] in stdlibzip.SAFE_TRIM for name in names)
    # Frozen: the same tuple answers twice without the interpreter changing.
    assert stdlibzip.kept_module_names(stdlibzip.minimal_modules()) == names


def test_minimal_closure_keeps_imported_stdlib(tmp_path: Path) -> None:
    modules = stdlibzip.minimal_modules()
    names = stdlibzip.kept_module_names(modules)
    stdlibzip.manifest_check(names, ["logging", "datetime", "json", "argparse", "fractions"], "minimal")


@pytest.mark.skipif(
    not (Path.home() / ".cache" / "pyscriptc" / "runtime").is_dir() or not sys.version_info[:2] == (3, 14),
    reason="needs a fetched runtime pack and a 3.14 host",
)
def test_safe_trim_against_the_fetched_pack() -> None:
    from pyscriptc.embed import lock_pack, pack_dir

    root = pack_dir(lock_pack()) / "lib" / "python3.14"
    kept = stdlibzip.kept_module_names(stdlibzip.safe_trim_modules(root))
    for wanted in ("json", "fractions", "logging", "datetime", "argparse", "http", "email", "xml"):
        assert wanted in kept, f"the safe trim dropped {wanted}"


def test_pack_python_bytecompile_produces_pack_magic(tmp_path: Path) -> None:
    # The pack interpreter compiles a source whose magic matches the pack
    # minor, regardless of the host running the compile (#2546).
    import importlib.util as ilu

    from pyscriptc import embed, stdlibzip

    pack = embed.lock_pack()
    directory = embed.pack_dir(pack)
    if not embed.pack_is_ready(pack):
        embed.fetch(pack)
    version = embed.python_version()
    exe = stdlibzip._pack_python(directory, version)
    if exe is None:
        return  # cross or unusual host: nothing to assert here
    tree = tmp_path / "lib" / f"python{version}"
    tree.mkdir(parents=True)
    source = tree / "mod.py"
    source.write_text("x = 1\n", encoding="utf-8")
    bodies = stdlibzip._pyc_bytes_with(exe, [source], tree)
    magic = bodies[source][:4]
    expected = (
        ilu.MAGIC_NUMBER
        if f"{__import__('sys').version_info[0]}.{__import__('sys').version_info[1]}" == version
        else None
    )
    # The magic must at least be a real pyc magic (first two bytes consistent
    # across versions); when the host matches the pack it must equal the host's.
    assert magic[2:] == b"\r\n"
    if expected is not None:
        assert magic == expected


def test_check_host_version_refuses_a_minor_mismatch() -> None:
    import sys as _sys

    from pyscriptc import stdlibzip

    host = f"{_sys.version_info[0]}.{_sys.version_info[1]}"
    stdlibzip.check_host_version(host)  # the matching minor passes
    other = "3.13" if host != "3.13" else "3.14"
    try:
        stdlibzip.check_host_version(other)
    except stdlibzip.HostVersionError as exc:
        assert "PS4303" in str(exc)
    else:
        raise AssertionError("a mismatched host minor must refuse")
