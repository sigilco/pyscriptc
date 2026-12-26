# SPDX-License-Identifier: Apache-2.0
"""Locked wheel staging into island bundles (issue #1462).

No test touches the network: wheels are built in memory and served to the
stager through the blob cache `load_wheel` reads, so every hash the stager
checks is the one the manifest carries.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from scripts.validate_schema import validate_document

from pyscriptc import bundlestaging, embed
from pyscriptc.bundleartifacts import Artifact, ArtifactManifest
from pyscriptc.bundletarget import target_from_lock
from pyscriptc.depsource import DepsError

MACOS = target_from_lock(embed.read_lock(), "macos-arm64")
VERSION = "3.14.9"
ANY_TAG = "py3-none-any"
MACOS_TAG = "cp314-cp314-macosx_11_0_arm64"


def record_hash(data: bytes) -> str:
    import base64

    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def make_wheel(
    name: str,
    members: dict[str, bytes],
    *,
    purelib: bool = True,
    requires: tuple[str, ...] = (),
) -> bytes:
    """A wheel built in memory, with a self-consistent RECORD."""
    info = f"{name}-1.0.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n" + "".join(
        f"Requires-Dist: {spec}\n" for spec in requires
    )
    content = {
        **members,
        f"{info}/METADATA": metadata.encode(),
        f"{info}/WHEEL": f"Wheel-Version: 1.0\nRoot-Is-Purelib: {str(purelib).lower()}\n".encode(),
    }
    rows = [f"{path},{record_hash(data)},{len(data)}" for path, data in content.items()]
    rows.append(f"{info}/RECORD,,")
    content[f"{info}/RECORD"] = ("\n".join(rows) + "\n").encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in content.items():
            archive.writestr(zipfile.ZipInfo(path, (2026, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


def artifact(name: str, data: bytes, *, tag: str = ANY_TAG, imports: tuple[str, ...] = ()) -> Artifact:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        uncompressed = sum(member.file_size for member in archive.infolist())
    return Artifact(
        distribution=name,
        version="1.0",
        filename=f"{name.replace('-', '_')}-1.0-{tag}.whl",
        sha256=hashlib.sha256(data).hexdigest(),
        tag=tag,
        marker=None,
        size=len(data),
        uncompressed_size=uncompressed,
        import_names=imports or (name.replace("-", "_"),),
        pure=tag == ANY_TAG,
    )


def manifest(*entries: tuple[Artifact, bytes]) -> ArtifactManifest:
    return ArtifactManifest(
        target=MACOS,
        lock_sha256="0" * 64,
        artifacts=tuple(entry for entry, _ in entries),
    )


def serve(cache: Path, *entries: tuple[Artifact, bytes]) -> Path:
    """Write every wheel's bytes into a blob cache under its manifest sha."""
    for entry, data in entries:
        blob = cache / "blobs" / "sha256" / entry.sha256[:2] / f"{entry.sha256}.whl"
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(data)
    return cache


def staged_files(site_packages: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(site_packages)): path.read_bytes()
        for path in sorted(site_packages.rglob("*"))
        if path.is_file()
    }


PURE = make_wheel("pure", {"pure/__init__.py": b"X = 1\n"})
PURE_A = artifact("pure", PURE)
NATIVE = make_wheel(
    "native",
    {
        "native/__init__.py": b"",
        "native/_speed.cpython-314-darwin.so": b"\xcf\xfa\xed\xfe",
        "native-1.0.dist-info/top_level.txt": b"native\n",
    },
    purelib=False,
)
NATIVE_A = artifact("native", NATIVE, tag=MACOS_TAG, imports=("native",))


# ------------------------------------------------------------ layout


def test_stages_exact_wheel_contents(tmp_path: Path) -> None:
    entries = ((PURE_A, PURE),)
    cache = serve(tmp_path / "cache", *entries)
    site = bundlestaging.stage_artifacts(manifest(*entries), cache, tmp_path / "lib", VERSION)
    files = staged_files(site)
    with zipfile.ZipFile(io.BytesIO(PURE)) as archive:
        for name in archive.namelist():
            assert files.pop(name) == archive.read(name)
    assert files == {}


def test_native_wheel_lands_with_its_extension(tmp_path: Path) -> None:
    entries = ((NATIVE_A, NATIVE),)
    cache = serve(tmp_path / "cache", *entries)
    site = bundlestaging.stage_artifacts(manifest(*entries), cache, tmp_path / "lib", VERSION)
    files = staged_files(site)
    assert files["native/_speed.cpython-314-darwin.so"] == b"\xcf\xfa\xed\xfe"
    assert "native-1.0.dist-info/METADATA" in files


def test_closure_stages_every_wheel(tmp_path: Path) -> None:
    dep_b = make_wheel("dep-b", {"dep_b/__init__.py": b""})
    dep_b_a = artifact("dep-b", dep_b)
    entries = ((PURE_A, PURE), (dep_b_a, dep_b))
    cache = serve(tmp_path / "cache", *entries)
    site = bundlestaging.stage_artifacts(manifest(*entries), cache, tmp_path / "lib", VERSION)
    files = staged_files(site)
    assert "pure/__init__.py" in files
    assert "dep_b/__init__.py" in files
    assert "dep-b-1.0.dist-info/METADATA" in files


def test_purelib_and_platlib_schemes_flatten(tmp_path: Path) -> None:
    data_wheel = make_wheel(
        "schemed",
        {
            "schemed/__init__.py": b"",
            "schemed-1.0.data/purelib/schemed/data.txt": b"payload",
            "schemed-1.0.data/platlib/_schemed.so": b"\xcf\xfa\xed\xfe",
        },
        purelib=False,
    )
    schemed = artifact("schemed", data_wheel, tag=MACOS_TAG)
    cache = serve(tmp_path / "cache", (schemed, data_wheel))
    site = bundlestaging.stage_artifacts(manifest((schemed, data_wheel)), cache, tmp_path / "lib", VERSION)
    files = staged_files(site)
    assert files["schemed/data.txt"] == b"payload"
    assert files["_schemed.so"] == b"\xcf\xfa\xed\xfe"


def test_empty_manifest_stages_an_empty_tree(tmp_path: Path) -> None:
    site = bundlestaging.stage_artifacts(manifest(), tmp_path / "cache", tmp_path / "lib", VERSION)
    assert site.is_dir() and staged_files(site) == {}


# ------------------------------------------------------------ fail closed


def test_hash_mismatch_refuses_with_ps3101(tmp_path: Path) -> None:
    entries = ((PURE_A, PURE),)
    cache = serve(tmp_path / "cache", *entries)
    blob = cache / "blobs" / "sha256" / PURE_A.sha256[:2] / f"{PURE_A.sha256}.whl"
    blob.write_bytes(b"corrupt")
    with pytest.raises(DepsError, match="PS3101"):
        bundlestaging.stage_artifacts(manifest(*entries), cache, tmp_path / "lib", VERSION)


def test_zip_traversal_refuses_before_writing(tmp_path: Path) -> None:
    bad = make_wheel("evil", {"evil/__init__.py": b"", "../outside.py": b"bad"})
    evil = artifact("evil", bad)
    entries = ((PURE_A, PURE), (evil, bad))
    cache = serve(tmp_path / "cache", *entries)
    with pytest.raises(DepsError, match="unsafe path"):
        bundlestaging.stage_artifacts(manifest(*entries), cache, tmp_path / "lib", VERSION)
    assert not (tmp_path / "lib" / f"python{VERSION}" / "site-packages").exists()
    assert not (tmp_path / "outside.py").exists()


def test_unsupported_data_scheme_refuses_ps3107(tmp_path: Path) -> None:
    bad = make_wheel("scripty", {"scripty/__init__.py": b"", "scripty-1.0.data/scripts/run": b"#!"})
    scripty = artifact("scripty", bad)
    cache = serve(tmp_path / "cache", (scripty, bad))
    with pytest.raises(bundlestaging.BundleStagingError, match="PS3107.*scripts"):
        bundlestaging.stage_artifacts(manifest((scripty, bad)), cache, tmp_path / "lib", VERSION)


def test_incompatible_wheel_tag_refuses_ps3107(tmp_path: Path) -> None:
    win = artifact("winpy", PURE, tag="cp314-cp314-win_amd64")
    cache = serve(tmp_path / "cache", (winpy := win, PURE))
    with pytest.raises(bundlestaging.BundleStagingError, match="PS3107"):
        bundlestaging.stage_artifacts(manifest((winpy, PURE)), cache, tmp_path / "lib", VERSION)


def test_late_refusal_leaves_nothing_staged(tmp_path: Path) -> None:
    """A refusal on the second wheel does not leave the first one staged."""
    bad = make_wheel("late", {"late-1.0.data/data/blob": b"x"})
    late = artifact("late", bad)
    entries = ((PURE_A, PURE), (late, bad))
    cache = serve(tmp_path / "cache", *entries)
    with pytest.raises(bundlestaging.BundleStagingError):
        bundlestaging.stage_artifacts(manifest(*entries), cache, tmp_path / "lib", VERSION)
    assert not (tmp_path / "lib" / f"python{VERSION}" / "site-packages").exists()


# ------------------------------------------------------------ the staged record


def test_manifest_lands_with_hashes_and_sizes(tmp_path: Path) -> None:
    entries = ((PURE_A, PURE), (NATIVE_A, NATIVE))
    cache = serve(tmp_path / "cache", *entries)
    staging = tmp_path / "bundle"
    staging.mkdir()
    (staging / "bin").mkdir()
    (staging / "bin" / "prog").write_bytes(b"elf" * 100)
    lib = staging / "lib"
    site = bundlestaging.stage_artifacts(manifest(*entries), cache, lib, VERSION)
    path = bundlestaging.write_manifest(staging, manifest(*entries), site)
    document = json.loads(path.read_text())
    schema = Path(__file__).resolve().parents[1] / "schema" / "bundle-artifacts.schema.json"
    assert validate_document(schema, document) == []
    assert document["schema"] == "pyscriptc.bundle-artifacts"
    assert {a["filename"] for a in document["artifacts"]} == {
        PURE_A.filename,
        NATIVE_A.filename,
    }
    assert {a["sha256"] for a in document["artifacts"]} == {
        PURE_A.sha256,
        NATIVE_A.sha256,
    }
    assert all("uncompressedSize" in a for a in document["artifacts"])
    dep_bytes = sum(p.stat().st_size for p in site.rglob("*") if p.is_file())
    sizes = document["sizes"]
    assert sizes["dependencyBytes"] == dep_bytes
    assert sizes["runtimeBytes"] == 300  # only bin/prog
    assert sizes["dependencyBytes"] + sizes["runtimeBytes"] >= 300


# ------------------------------------------------------------ selection helpers


def test_exclude_artifacts_drops_named_roots() -> None:
    entries = ((PURE_A, PURE), (NATIVE_A, NATIVE))
    kept = bundlestaging.exclude_artifacts(manifest(*entries), ["native"])
    assert [a.distribution for a in kept.artifacts] == ["pure"]
    # A distribution-spelling root matches the wheel's module name too.
    kept = bundlestaging.exclude_artifacts(manifest(*entries), ["pure"])
    assert [a.distribution for a in kept.artifacts] == ["native"]
    whole = manifest(*entries)
    assert bundlestaging.exclude_artifacts(whole, []) is whole


def test_provided_names_covers_distributions_and_imports() -> None:
    names = bundlestaging.provided_names(manifest((PURE_A, PURE), (NATIVE_A, NATIVE)))
    assert {"pure", "native"} <= names


# ------------------------------------------------------------ closure selection


def test_select_artifacts_stages_the_transitive_closure(tmp_path: Path) -> None:
    """Only the wheels the import roots need: their deps follow Requires-Dist."""
    dep_b = make_wheel("dep-b", {"dep_b/__init__.py": b""})
    dep_b_a = artifact("dep-b", dep_b)
    # `pure` declares it needs dep-b; `native` is unrelated to the roots.
    pure_with_dep = make_wheel("pure", {"pure/__init__.py": b"X = 1\n"}, requires=("dep-b",))
    pure_dep_a = artifact("pure", pure_with_dep)

    entries = ((pure_dep_a, pure_with_dep), (dep_b_a, dep_b), (NATIVE_A, NATIVE))
    cache = serve(tmp_path / "cache", *entries)
    chosen = bundlestaging.select_artifacts(manifest(*entries), ["pure"], cache)
    assert [a.distribution for a in chosen.artifacts] == ["pure", "dep-b"]
    site = bundlestaging.stage_artifacts(chosen, cache, tmp_path / "lib", VERSION)
    files = staged_files(site)
    assert "pure/__init__.py" in files and "dep_b/__init__.py" in files
    assert "native/__init__.py" not in files


def test_select_artifacts_matches_import_names(tmp_path: Path) -> None:
    """`yaml` reaches `pyyaml` through the wheel's verified import_names."""
    pyyaml = make_wheel("pyyaml", {"yaml/__init__.py": b"", "yaml/_yaml.pyx": b""})
    pyyaml_a = artifact("pyyaml", pyyaml, imports=("yaml",))
    entries = ((pyyaml_a, pyyaml),)
    cache = serve(tmp_path / "cache", *entries)
    chosen = bundlestaging.select_artifacts(manifest(*entries), ["yaml"], cache)
    assert [a.distribution for a in chosen.artifacts] == ["pyyaml"]
    site = bundlestaging.stage_artifacts(chosen, cache, tmp_path / "lib", VERSION)
    assert "yaml/__init__.py" in staged_files(site)


def test_select_artifacts_without_roots_stages_nothing(tmp_path: Path) -> None:
    entries = ((PURE_A, PURE),)
    cache = serve(tmp_path / "cache", *entries)
    chosen = bundlestaging.select_artifacts(manifest(*entries), [], cache)
    assert chosen.artifacts == ()
    site = bundlestaging.stage_artifacts(chosen, cache, tmp_path / "lib", VERSION)
    assert staged_files(site) == {}


# ------------------------------------------------------------ embed integration


def test_stage_bundle_prefers_locked_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`stage_bundle` with a manifest stages wheels, never the host scan."""
    pack = tmp_path / "pack"
    (pack / "include" / f"python{VERSION}").mkdir(parents=True)
    libdir = pack / "lib"
    libdir.mkdir()
    (libdir / f"libpython{VERSION}.so.1.0").write_bytes(b"")
    import os
    import sys

    if sys.platform == "darwin":
        (libdir / f"libpython{VERSION}.dylib").write_bytes(b"")
    else:
        os.symlink(f"libpython{VERSION}.so.1.0", libdir / f"libpython{VERSION}.so")
    stdlib = libdir / f"python{VERSION}"
    stdlib.mkdir()
    (stdlib / "os.py").write_text("", encoding="utf-8")
    (stdlib / "lib-dynload").mkdir()

    binary = tmp_path / "prog"
    binary.write_bytes(b"elf")

    calls = {"host_scan": 0}

    def host_scan(*args: object, **kwargs: object) -> None:
        calls["host_scan"] += 1
        raise AssertionError("host site-packages scan ran under a locked manifest")

    monkeypatch.setattr(embed.sitedeps, "stage_site_packages", host_scan)
    entries = ((PURE_A, PURE),)
    cache = serve(tmp_path / "cache", *entries)
    staged = embed.stage_bundle(
        binary,
        pack,
        VERSION,
        binary,
        dependency_roots=[],
        artifact_manifest=manifest(*entries),
        dep_cache=cache,
    )
    assert calls["host_scan"] == 0
    out_dir = staged.parent.parent
    site = out_dir / "lib" / f"python{VERSION}" / "site-packages"
    assert (site / "pure" / "__init__.py").read_bytes() == b"X = 1\n"
    assert (site / "pure-1.0.dist-info" / "METADATA").is_file()
    record = json.loads((out_dir / bundlestaging.MANIFEST_NAME).read_text())
    assert record["schema"] == "pyscriptc.bundle-artifacts"
    assert record["sizes"]["dependencyBytes"] > 0
