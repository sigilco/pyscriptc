# SPDX-License-Identifier: Apache-2.0
"""Locked wheel artifacts for bundle targets (issue #1461): selection, verification, manifest.

No test touches the network: selection reads a static uv lock, and the wheels
that are fetched are built here and served through the `deps._urlopen` seam.
"""

from __future__ import annotations

import base64
import copy
import dataclasses
import hashlib
import io
import json
import warnings
import zipfile
from pathlib import Path
from typing import Any

import packaging.markers
import pytest
from scripts.validate_schema import validate_document

from pyscriptc import bundleartifacts, deps, embed
from pyscriptc.bundleartifacts import ArtifactError, select_wheels
from pyscriptc.bundletarget import BundleTarget, BundleTargetError, target_from_lock

UNIVERSAL = (Path(__file__).parent / "fixtures" / "bundle_artifacts" / "pylock.universal.toml").read_text(
    encoding="utf-8"
)
MACOS = target_from_lock(embed.read_lock(), "macos-arm64")
LINUX = target_from_lock(embed.read_lock(), "linux-x86_64")
FREE_THREADED = dataclasses.replace(MACOS, abi="cp314t")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_NO_TELEMETRY", "1")

    def no_network(url: str) -> bytes:
        raise AssertionError(f"network read of {url}")

    monkeypatch.setattr(deps, "_urlopen", no_network)


def package(
    name: str,
    tags: list[str],
    *,
    version: str = "1.0",
    marker: str | None = None,
    sdist: bool = False,
    hashes: str = f'sha256 = "{"a" * 64}"',
) -> str:
    out = f'[[packages]]\nname = "{name}"\nversion = "{version}"\n'
    if marker is not None:
        out += f"marker = {json.dumps(marker)}\n"
    if sdist:
        out += f'sdist = {{ url = "https://files.example/{name}-{version}.tar.gz", hashes = {{ {hashes} }} }}\n'
    if tags:
        stem = name.replace("-", "_")
        rows = ", ".join(
            f'{{ url = "https://files.example/{stem}-{version}-{tag}.whl", hashes = {{ {hashes} }} }}' for tag in tags
        )
        out += f"wheels = [{rows}]\n"
    return out


def lock(*packages: str, header: str = "") -> str:
    return f'lock-version = "1.0"\ncreated-by = "uv"\n{header}\n' + "\n".join(packages)


def files(lock_text: str, target: BundleTarget, **options: Any) -> dict[str, str]:
    return {w.distribution: w.filename for w in select_wheels(lock_text, target, **options)}


# ------------------------------------------------------------ selection over a real uv lock


def test_macos_arm64_selects_the_expected_artifacts() -> None:
    assert files(UNIVERSAL, MACOS) == {
        "cffi": "cffi-2.1.1-cp314-cp314-macosx_11_0_arm64.whl",
        "click": "click-8.5.1-py3-none-any.whl",
        "cryptography": "cryptography-50.0.2-cp311-abi3-macosx_11_0_arm64.whl",
        "pycparser": "pycparser-3.12-py3-none-any.whl",
        "pyyaml": "pyyaml-6.0.3-cp314-cp314-macosx_11_0_arm64.whl",
    }


def test_host_toolchain_never_enters_the_bundle() -> None:
    # ziglang only runs on the compile host: its macosx_13_0 wheels cannot
    # satisfy an macOS >= 11 target, and it must not ship in the bundle.
    text = lock(
        package("ziglang", ["py3-none-macosx_13_0_arm64"]),
        package("pathspec", ["py3-none-any"]),
    )
    chosen = files(text, MACOS)
    assert chosen == {"pathspec": "pathspec-1.0-py3-none-any.whl"}


def test_selection_records_the_lock_row() -> None:
    (pyyaml,) = [w for w in select_wheels(UNIVERSAL, MACOS) if w.distribution == "pyyaml"]
    assert pyyaml.version == "6.0.3"
    assert pyyaml.sha256 == "34d5fcd24b8445fadc33f9cf348c1047101756fd760b4dacb5c3e99755703310"
    assert pyyaml.size == 173809
    assert pyyaml.tag == "cp314-cp314-macosx_11_0_arm64"
    assert pyyaml.url.startswith("https://files.pythonhosted.org/")
    assert pyyaml.marker is None
    (pycparser,) = [w for w in select_wheels(UNIVERSAL, MACOS) if w.distribution == "pycparser"]
    assert pycparser.marker == 'implementation_name != "PyPy"'


def test_free_threaded_target_selects_cp314t_wheels() -> None:
    chosen = files(UNIVERSAL, FREE_THREADED)
    assert chosen["pyyaml"] == "pyyaml-6.0.3-cp314-cp314t-macosx_11_0_arm64.whl"
    assert chosen["cffi"] == "cffi-2.1.1-cp314-cp314t-macosx_11_0_arm64.whl"
    assert chosen["cryptography"] == "cryptography-50.0.2-cp314-cp314t-macosx_11_0_arm64.whl"


@pytest.mark.parametrize(
    ("floor", "cryptography"),
    [
        ("2.17", "manylinux2014_x86_64.manylinux_2_17_x86_64"),
        ("2.28", "manylinux_2_28_x86_64"),
        ("2.35", "manylinux_2_34_x86_64"),
    ],
)
def test_linux_wheels_follow_the_glibc_floor(floor: str, cryptography: str) -> None:
    chosen = files(UNIVERSAL, dataclasses.replace(LINUX, libc_floor=floor))
    assert chosen["cryptography"] == f"cryptography-50.0.2-cp311-abi3-{cryptography}.whl"
    assert chosen["pyyaml"].startswith("pyyaml-6.0.3-cp314-cp314-manylinux2014_x86_64")


def test_compressed_platform_set_matches_by_its_best_member() -> None:
    (pyyaml,) = [w for w in select_wheels(UNIVERSAL, LINUX) if w.distribution == "pyyaml"]
    assert pyyaml.filename.endswith("manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl")
    assert pyyaml.tag == "cp314-cp314-manylinux_2_17_x86_64"


def test_musl_target_selects_musllinux_wheels() -> None:
    chosen = files(UNIVERSAL, dataclasses.replace(LINUX, libc="musl", libc_floor="1.2"))
    assert chosen["pyyaml"] == "pyyaml-6.0.3-cp314-cp314-musllinux_1_2_x86_64.whl"
    assert chosen["cryptography"] == "cryptography-50.0.2-cp311-abi3-musllinux_1_2_x86_64.whl"


# ------------------------------------------------------------ tag semantics


@pytest.mark.parametrize(
    ("tags", "tag"),
    [
        (["py2.py3-none-any"], "py3-none-any"),
        (["cp313.cp314-cp313.cp314-macosx_11_0_arm64"], "cp314-cp314-macosx_11_0_arm64"),
        (["cp315-abi3.abi3t-macosx_11_0_arm64", "cp39.cp311-abi3-macosx_11_0_arm64"], "cp311-abi3-macosx_11_0_arm64"),
        (["cp314-cp314-macosx_10_13_x86_64.macosx_11_0_universal2"], "cp314-cp314-macosx_11_0_universal2"),
    ],
)
def test_compressed_tag_syntax(tags: list[str], tag: str) -> None:
    (chosen,) = select_wheels(lock(package("demo", tags)), MACOS)
    assert chosen.tag == tag


def test_preference_runs_from_exact_abi_to_stable_abi_to_pure() -> None:
    tags = [
        "py3-none-any",
        "cp39-abi3-macosx_11_0_arm64",
        "cp311-abi3-macosx_11_0_arm64",
        "cp314-cp314-macosx_11_0_arm64",
    ]
    remaining = list(tags)
    for expected in reversed(tags):
        (chosen,) = select_wheels(lock(package("demo", remaining)), MACOS)
        assert chosen.tag == expected
        remaining.remove(expected)


@pytest.mark.parametrize(
    "tag",
    [
        "cp314-cp314t-macosx_11_0_arm64",
        "cp313-cp313-macosx_11_0_arm64",
        "cp315-abi3-macosx_11_0_arm64",
        "cp314-cp314-macosx_14_0_arm64",
        "cp314-cp314-macosx_11_0_x86_64",
        "cp314-cp314-manylinux_2_17_aarch64",
    ],
)
def test_standard_runtime_rejects_the_wheel(tag: str) -> None:
    with pytest.raises(ArtifactError) as info:
        select_wheels(lock(package("demo", [tag])), MACOS)
    assert info.value.code == "PS3106"
    assert f"demo 1.0 locks only wheels tagged {tag}" in info.value.message
    assert "macos-arm64 (CPython 3.14.9, ABI cp314, macOS >= 11.0)" in info.value.message


def test_a_higher_declared_floor_admits_the_newer_wheel() -> None:
    newer = lock(package("demo", ["cp314-cp314-macosx_14_0_arm64"]))
    assert files(newer, dataclasses.replace(MACOS, macos_floor="14.0"))


def test_bare_linux_wheel_is_not_portable() -> None:
    with pytest.raises(ArtifactError, match="cp314-cp314-linux_x86_64"):
        select_wheels(lock(package("demo", ["cp314-cp314-linux_x86_64"])), LINUX)


# ------------------------------------------------------------ refusals


def test_every_package_without_a_wheel_is_named() -> None:
    text = lock(
        package("alpha", ["cp314-cp314t-macosx_11_0_arm64"]),
        package("fine", ["py3-none-any"]),
        package("omega", ["cp314-cp314-win_amd64"], sdist=True),
        package("windows-only", ["cp314-cp314-win_amd64"], marker="sys_platform == 'win32'"),
    )
    with pytest.raises(ArtifactError) as info:
        select_wheels(text, MACOS)
    message = info.value.message
    assert "alpha 1.0 locks only wheels tagged cp314-cp314t-macosx_11_0_arm64" in message
    assert "omega 1.0 locks only wheels tagged cp314-cp314-win_amd64; its sdist is never built" in message
    assert "windows-only" not in message and "fine" not in message


@pytest.mark.parametrize("tags", [[], ["cp314-cp314-win_amd64"]])
def test_an_sdist_is_never_selected(tags: list[str]) -> None:
    with pytest.raises(ArtifactError, match="its sdist is never built"):
        select_wheels(lock(package("demo", tags, sdist=True)), MACOS)


def test_non_wheel_source_is_refused() -> None:
    text = lock('[[packages]]\nname = "local"\ndirectory = { path = "../local" }\n')
    with pytest.raises(ArtifactError, match="local is locked from a directory source, not a wheel"):
        select_wheels(text, MACOS)


def test_wheel_without_sha256_is_refused() -> None:
    text = lock(package("demo", ["py3-none-any"], hashes=f'sha512 = "{"b" * 128}"'))
    with pytest.raises(ArtifactError, match="no sha256 hash"):
        select_wheels(text, MACOS)


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("lock-version = [", "invalid pylock TOML"),
        ('lock-version = "2.0"\ncreated-by = "x"\n', "invalid pylock|not supported"),
        (lock(package("demo", ["py3-none-any"], marker="not a marker")), "invalid pylock"),
        (lock(package("demo", ["py3-none-any"]), header='requires-python = ">=3.15"'), "Python version"),
        (lock(package("demo", ["py3-none-any"]), package("demo", ["py3-none-any"])), "Multiple packages"),
        (lock(package("demo", ["py3-none-any"], marker="extra == 'x'")), "cannot evaluate a lock marker"),
    ],
)
def test_unusable_lock_is_refused(text: str, match: str) -> None:
    with pytest.raises(ArtifactError, match=match):
        select_wheels(text, MACOS)


def test_empty_resolution_selects_nothing() -> None:
    assert select_wheels('lock-version = "1.0"\ncreated-by = "pyscriptc"\n', MACOS) == []


def test_lock_stamped_by_deps_is_accepted() -> None:
    stamp = f'\n[tool.pyscriptc]\ninput-digest = "{"d" * 64}"\npython = "3.14"\n'
    assert files(lock(package("demo", ["py3-none-any"])) + stamp, MACOS)


# ------------------------------------------------------------ markers


MARKED = lock(
    package("on-darwin", ["py3-none-any"], marker="sys_platform == 'darwin'"),
    package("on-linux", ["py3-none-any"], marker="sys_platform == 'linux' and platform_machine == 'x86_64'"),
    package("on-windows", ["py3-none-any"], marker="os_name == 'nt' or platform_system == 'Windows'"),
    package("old-patch", ["py3-none-any"], marker="python_full_version < '3.14.9'"),
    package("cpython", ["py3-none-any"], marker="platform_python_implementation == 'CPython'"),
    package("split", ["py3-none-any"], version="1.0", marker="sys_platform == 'darwin'"),
    package("split", ["py3-none-any"], version="2.0", marker="sys_platform != 'darwin'"),
)


@pytest.mark.parametrize(
    ("target", "expected", "split"),
    [(MACOS, {"on-darwin", "cpython", "split"}, "1.0"), (LINUX, {"on-linux", "cpython", "split"}, "2.0")],
    ids=["macos", "linux"],
)
def test_markers_follow_the_target_not_the_host(
    monkeypatch: pytest.MonkeyPatch, target: BundleTarget, expected: set[str], split: str
) -> None:
    hostile = {
        "implementation_name": "graalpy",
        "implementation_version": "1.0",
        "os_name": "nt",
        "platform_machine": "AMD64",
        "platform_python_implementation": "GraalVM",
        "platform_release": "10",
        "platform_system": "Windows",
        "platform_version": "10.0",
        "python_full_version": "3.8.0",
        "python_version": "3.8",
        "sys_platform": "win32",
    }
    monkeypatch.setattr(packaging.markers, "default_environment", lambda: dict(hostile))
    chosen = {w.distribution: w.version for w in select_wheels(MARKED, target)}
    assert set(chosen) == expected
    assert chosen["split"] == split


def test_dependency_groups_and_extras_select_marked_packages() -> None:
    text = lock(
        package("base", ["py3-none-any"]),
        package("grouped", ["py3-none-any"], marker="'dev' in dependency_groups"),
        package("extra", ["py3-none-any"], marker="'yaml' in extras"),
        package("default", ["py3-none-any"], marker="'main' in dependency_groups"),
        header='default-groups = ["main"]\ndependency-groups = ["main", "dev"]\nextras = ["yaml"]',
    )
    assert set(files(text, MACOS)) == {"base", "default"}
    assert set(files(text, MACOS, extras=["yaml"], dependency_groups=["dev"])) == {"base", "grouped", "extra"}
    assert set(files(text, MACOS, dependency_groups=[])) == {"base"}


@pytest.mark.parametrize(
    ("marker", "included"),
    [
        ("sys_platform == 'darwin' and platform_release >= '22.0'", False),
        ("sys_platform == 'linux' or platform_release >= '22.0'", True),
        ("sys_platform == 'win32' and ('microsoft' in platform_release or platform_version == 'x')", False),
        ("sys_platform != 'platform_release'", True),
    ],
)
def test_host_only_variable_that_cannot_change_the_answer(marker: str, included: bool) -> None:
    chosen = select_wheels(lock(package("demo", ["py3-none-any"], marker=marker)), LINUX)
    assert bool(chosen) is included
    if included:
        # The manifest records the lock's marker, not the settled constant.
        assert chosen[0].marker == str(packaging.markers.Marker(marker))


@pytest.mark.parametrize(
    "marker",
    [
        "sys_platform == 'linux' and platform_release >= '22.0'",
        "'microsoft' in platform_release",
        "platform_version != '1'",
        "platform_release == platform_version",
    ],
)
def test_marker_that_depends_on_an_undeclared_variable_is_refused(marker: str) -> None:
    with pytest.raises(BundleTargetError) as info:
        select_wheels(lock(package("demo", ["py3-none-any"], marker=marker)), LINUX)
    assert info.value.code == "PS3105"
    assert "linux-x86_64 does not declare `platform_" in info.value.message


def test_lock_environments_are_answered_for_the_target() -> None:
    header = "environments = [\"sys_platform == 'darwin' and platform_release >= '1'\", \"sys_platform == 'linux'\"]"
    assert files(lock(package("demo", ["py3-none-any"]), header=header), LINUX)
    darwin_only = lock(package("demo", ["py3-none-any"]), header="environments = [\"sys_platform == 'darwin'\"]")
    with pytest.raises(ArtifactError, match="environments specified in the lock"):
        select_wheels(darwin_only, LINUX)


# ------------------------------------------------------------ verification and manifest


def record_hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def make_wheel(
    name: str,
    members: dict[str, bytes],
    *,
    dist_info: str | None = None,
    purelib: bool = True,
    drop: tuple[str, ...] = (),
    extra_record: tuple[str, ...] = (),
) -> bytes:
    """A wheel built in memory; `drop` removes archive members after RECORD is written."""
    info = dist_info or f"{name}-1.0.dist-info"
    content = {
        **members,
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n".encode(),
        f"{info}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: {str(purelib).lower()}\n".encode(),
    }
    rows = [f"{path},{record_hash(data)},{len(data)}" for path, data in content.items()]
    rows += [*extra_record, f"{info}/RECORD,,"]
    content[f"{info}/RECORD"] = ("\n".join(rows) + "\n").encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in content.items():
            if path not in drop:
                archive.writestr(zipfile.ZipInfo(path, (2026, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


PURE_NAME = "pure-1.0-py3-none-any.whl"
NATIVE_NAME = "native-1.0-cp314-cp314-macosx_11_0_arm64.whl"
PURE = make_wheel("pure", {"pure/__init__.py": b"X = 1\n"})
NATIVE = make_wheel(
    "native",
    {
        "native/__init__.py": b"",
        "native/_speed.cpython-314-darwin.so": b"\xcf\xfa\xed\xfe",
        "_native_backend.cpython-314-darwin.so": b"\xcf\xfa\xed\xfe",
        "native-1.0.dist-info/top_level.txt": b"native\n",
    },
    purelib=False,
)


def locked(name: str, filename: str, data: bytes, *, size: int | None = None) -> str:
    size_field = f"size = {len(data) if size is None else size}, "
    return (
        f'[[packages]]\nname = "{name}"\nversion = "1.0"\nwheels = [{{ url = "https://files.example/{filename}", '
        f'{size_field}hashes = {{ sha256 = "{hashlib.sha256(data).hexdigest()}" }} }}]\n'
    )


SERVED = lock(locked("pure", PURE_NAME, PURE), locked("native", NATIVE_NAME, NATIVE))


def serve(monkeypatch: pytest.MonkeyPatch, wheels: dict[str, bytes]) -> list[str]:
    fetched: list[str] = []

    def urlopen(url: str) -> bytes:
        name = url.rsplit("/", 1)[-1]
        fetched.append(name)
        return wheels[name]

    monkeypatch.setattr(deps, "_urlopen", urlopen)
    return fetched


def test_manifest_schema(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    serve(monkeypatch, {PURE_NAME: PURE, NATIVE_NAME: NATIVE})
    manifest = bundleartifacts.resolve_manifest(SERVED, MACOS, tmp_path)
    with zipfile.ZipFile(io.BytesIO(NATIVE)) as archive:
        native_unpacked = sum(member.file_size for member in archive.infolist())
    with zipfile.ZipFile(io.BytesIO(PURE)) as archive:
        pure_unpacked = sum(member.file_size for member in archive.infolist())
    document = json.loads(manifest.to_json())
    assert document == {
        "schema": "pyscriptc.bundle-artifacts",
        "schemaVersion": 1,
        "target": {
            "platform": "macos-arm64",
            "implementation": "cpython",
            "pythonVersion": "3.14.9",
            "abi": "cp314",
            "freeThreaded": False,
            "system": "macos",
            "arch": "arm64",
            "macosFloor": "11.0",
            "libc": None,
            "libcFloor": None,
        },
        "lockSha256": hashlib.sha256(SERVED.encode()).hexdigest(),
        "artifacts": [
            {
                "distribution": "native",
                "version": "1.0",
                "filename": NATIVE_NAME,
                "sha256": hashlib.sha256(NATIVE).hexdigest(),
                "tag": "cp314-cp314-macosx_11_0_arm64",
                "marker": None,
                "size": len(NATIVE),
                "uncompressedSize": native_unpacked,
                "importNames": ["_native_backend", "native"],
                "pure": False,
            },
            {
                "distribution": "pure",
                "version": "1.0",
                "filename": PURE_NAME,
                "sha256": hashlib.sha256(PURE).hexdigest(),
                "tag": "py3-none-any",
                "marker": None,
                "size": len(PURE),
                "uncompressedSize": pure_unpacked,
                "importNames": ["pure"],
                "pure": True,
            },
        ],
    }
    assert "files.example" not in manifest.to_json()
    schema = Path(__file__).resolve().parents[1] / "schema" / "bundle-artifacts.schema.json"
    assert validate_document(schema, document) == []

    missing_target_key = copy.deepcopy(document)
    del missing_target_key["target"]["abi"]
    wrong_type = copy.deepcopy(document)
    wrong_type["artifacts"][0]["size"] = str(wrong_type["artifacts"][0]["size"])
    assert validate_document(schema, missing_target_key)
    assert validate_document(schema, wrong_type)


def test_populated_cache_needs_no_network(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fetched = serve(monkeypatch, {PURE_NAME: PURE, NATIVE_NAME: NATIVE})
    first = bundleartifacts.resolve_manifest(SERVED, MACOS, tmp_path)
    assert sorted(fetched) == [NATIVE_NAME, PURE_NAME]

    def no_network(url: str) -> bytes:
        raise AssertionError(url)

    monkeypatch.setattr(deps, "_urlopen", no_network)
    for offline in (False, True):
        again = bundleartifacts.resolve_manifest(SERVED, MACOS, tmp_path, offline=offline)
        assert again.to_json() == first.to_json()
    assert [bundleartifacts.load_wheel(a, tmp_path) for a in first.artifacts] == [NATIVE, PURE]


def test_offline_without_a_cached_blob_is_refused(tmp_path: Path) -> None:
    with pytest.raises(deps.DepsError, match="not cached"):
        bundleartifacts.resolve_manifest(SERVED, MACOS, tmp_path, offline=True)


def test_load_wheel_rejects_a_changed_blob(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    serve(monkeypatch, {PURE_NAME: PURE})
    manifest = bundleartifacts.resolve_manifest(lock(locked("pure", PURE_NAME, PURE)), MACOS, tmp_path)
    (blob,) = tmp_path.glob("blobs/sha256/*/*.whl")
    blob.write_bytes(NATIVE)
    with pytest.raises(deps.DepsError, match="not cached"):
        bundleartifacts.load_wheel(manifest.artifacts[0], tmp_path)


def test_downloaded_bytes_must_match_the_lock_hash(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    serve(monkeypatch, {PURE_NAME: NATIVE})
    with pytest.raises(deps.DepsError, match="does not match the lock"):
        bundleartifacts.resolve_manifest(lock(locked("pure", PURE_NAME, PURE)), MACOS, tmp_path)
    assert not list(tmp_path.glob("blobs/sha256/*/*.whl"))


def selection_for(data: bytes, **changes: Any) -> bundleartifacts.SelectedWheel:
    (wheel,) = select_wheels(lock(locked("pure", PURE_NAME, data)), MACOS)
    return dataclasses.replace(wheel, **changes)


def test_verify_wheel_checks_the_hash_and_size_itself() -> None:
    with pytest.raises(deps.DepsError, match="sha256 .* does not match the lock"):
        bundleartifacts.verify_wheel(selection_for(PURE), NATIVE)
    with pytest.raises(deps.DepsError, match="size .* does not match the lock"):
        bundleartifacts.verify_wheel(selection_for(PURE, size=1), PURE)


def _duplicated() -> bytes:
    buffer = io.BytesIO(PURE)
    with warnings.catch_warnings(), zipfile.ZipFile(buffer, "a") as archive:
        warnings.simplefilter("ignore")
        archive.writestr("pure/__init__.py", b"X = 1\n")
    return buffer.getvalue()


def _without(path: str) -> bytes:
    return make_wheel("pure", {"pure/__init__.py": b""}, drop=(path,))


@pytest.mark.parametrize(
    ("data", "match"),
    [
        (b"not a zip", "not a readable wheel"),
        (_duplicated(), "duplicate member"),
        (_without("pure/__init__.py"), "RECORD lists pure/__init__.py"),
        (_without("pure-1.0.dist-info/RECORD"), "no RECORD"),
        (_without("pure-1.0.dist-info/WHEEL"), "no WHEEL file"),
        (make_wheel("pure", {}, extra_record=(f"pure/gone.py,{record_hash(b'')},0",)), "RECORD lists pure/gone.py"),
        (make_wheel("pure", {"../escape.py": b""}), "unsafe path"),
        (make_wheel("pure", {}, dist_info="other-1.0.dist-info"), "other-1.0.dist-info is not pure 1.0"),
        (make_wheel("pure", {}, dist_info="pure-2.0.dist-info"), "pure-2.0.dist-info is not pure 1.0"),
        (make_wheel("pure", {}, dist_info="pure.dist-info"), "pure.dist-info is not pure 1.0"),
    ],
    ids=[
        "not-zip",
        "duplicate",
        "missing-member",
        "no-record",
        "no-wheel",
        "extra-record-row",
        "traversal",
        "wrong-name",
        "wrong-version",
        "no-version",
    ],
)
def test_tampered_wheel_is_refused(data: bytes, match: str) -> None:
    with pytest.raises(deps.DepsError, match=match) as info:
        bundleartifacts.verify_wheel(selection_for(data), data)
    assert info.value.code == "PS3101"


def test_record_hash_mismatch_is_refused() -> None:
    stale = make_wheel("pure", {}, extra_record=(f"pure-1.0.dist-info/METADATA,{record_hash(b'other')},0",))
    with pytest.raises(deps.DepsError, match="does not match its RECORD hash"):
        bundleartifacts.verify_wheel(selection_for(stale), stale)
