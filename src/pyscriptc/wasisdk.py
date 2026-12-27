"""The pinned wasi-sdk, for the wasm target lanes (issue #1765).

zig only ever bundles a preview1 wasi-libc: the wasip2/wasip3 sysroots live
in wasi-sdk exclusively, so a wasm target needs wasi-sdk regardless — and
once it is there, zig contributes nothing to the wasm lane. This module pins
the sdk the way `wasm_adapter` pins the preview1 adapter: version, per-platform
archive URL and sha256, fetched and verified before use. The compile consumes
two things out of the extracted tree:

- `bin/clang` — a real clang (wasi-sdk 34 ships LLVM 23) that reads the
  emitted `.ll` with `-x ir` and compiles the runtime C units, and
- `share/wasi-sysroot` — the libc/CRT for `wasm32-wasip1` (and p2/p3), which
  the clang configuration file already points at, so no `--sysroot` flag is
  needed.

The extraction is heavy (~190 MiB compressed), so it happens once into the
cache directory and the verified tree is reused.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import tarfile
import urllib.request
from pathlib import Path

from pyscriptc.errors import IRError
from pyscriptc.tacc import tget

WASI_SDK_VERSION = "34.0"
# The digests are the release asset sha256s published by the wasi-sdk project
# (the linux x86_64 one is additionally verified against a local download).
_ASSETS = {
    ("Linux", "x86_64"): ("x86_64-linux", "b761e3a0721dbae9c09a0059e5fdb2bf917d1b4a8a7b430fb3b5aafb0984b2c4"),
    ("Linux", "aarch64"): ("arm64-linux", "f7e243dff54d60bcc576e94d6166b69f410f2500ae4a9ceef34315be10e77971"),
    ("Linux", "arm64"): ("arm64-linux", "f7e243dff54d60bcc576e94d6166b69f410f2500ae4a9ceef34315be10e77971"),
    ("Darwin", "arm64"): ("arm64-macos", "9c59398106b417f8f14913380fdf0097a8cc0ff4af9eb3ce0065a859e88d49e9"),
    ("Darwin", "x86_64"): ("x86_64-macos", "87d27fa8adc68dee59bfbf2e22a6d34ef717c34d6bf1d8af2a56fc929d9ce0eb"),
    ("Windows", "AMD64"): ("x86_64-windows", "cccb5c323a9b34f0349a9b09e8804a0a7632c68c3310f4b5f437ed57d7e71d8f"),
    ("Windows", "ARM64"): ("arm64-windows", "45e1c71f3e965621e7b98ebe1d37b0e4b1f77f3e8072113ffb4534e67b1a4b7c"),
}
_URL = "https://github.com/WebAssembly/wasi-sdk/releases/download/wasi-sdk-{major}/wasi-sdk-{version}-{suffix}.tar.gz"

_SDK_ENV = "PYSC_WASI_SDK"


def cache_dir() -> Path:
    override = tget(os.environ, "PYSC_WASI_CACHE_DIR")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "pyscriptc" / "wasm"


def _asset() -> tuple[str, str]:
    key = (platform.system(), platform.machine())
    found = _ASSETS.get(key)
    if found is None:
        raise IRError(
            f"no pinned wasi-sdk asset for {key[0]}/{key[1]}; set {_SDK_ENV} to an "
            "unpacked wasi-sdk directory to use the wasm targets here"
        )
    return found


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sdk_dir() -> Path:
    """The unpacked, verified wasi-sdk tree, fetching and extracting it if needed."""
    override = os.environ.get(_SDK_ENV)
    if override:
        path = Path(override)
        if not (path / "bin" / "clang").is_file():
            raise IRError(f"{_SDK_ENV} points at a tree without bin/clang: {path}")
        return path
    suffix, expected = _asset()
    root = cache_dir() / f"wasi-sdk-{WASI_SDK_VERSION}-{suffix}"
    clang = root / "bin" / "clang"
    if clang.is_file() or (os.name == "nt" and (root / "bin" / "clang.exe").is_file()):
        return root
    root.parent.mkdir(parents=True, exist_ok=True)
    archive = root.parent / f"wasi-sdk-{WASI_SDK_VERSION}-{suffix}.tar.gz"
    url = _URL.format(major=WASI_SDK_VERSION.split(".")[0], version=WASI_SDK_VERSION, suffix=suffix)
    if not archive.is_file() or _sha256(archive) != expected:
        tmp = archive.with_suffix(".tmp")
        try:
            with urllib.request.urlopen(url, timeout=600) as response:  # noqa: S310
                tmp.write_bytes(response.read())
        except OSError as exc:
            raise IRError(f"could not fetch wasi-sdk from {url}: {exc}") from exc
        digest = _sha256(tmp)
        if digest != expected:
            tmp.unlink(missing_ok=True)
            raise IRError(f"wasi-sdk from {url} has sha256 {digest}, expected {expected}; refusing to compile with it")
        tmp.replace(archive)
    # The tarball carries one top-level directory (`wasi-sdk-34.0-<suffix>`);
    # extract into a scratch dir and rename so a partial extraction never
    # looks like a finished one.
    scratch = root.with_name(root.name + ".extracting")
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    with tarfile.open(archive) as tar:
        tar.extractall(scratch, filter="data")
    unpacked = scratch / f"wasi-sdk-{WASI_SDK_VERSION}-{suffix}"
    if not unpacked.is_dir():
        # Defensive: the asset naming has been stable across releases, but a
        # layout change must fail loudly here rather than as a missing clang.
        candidates = [child for child in scratch.iterdir() if child.is_dir()]
        if len(candidates) != 1:
            shutil.rmtree(scratch, ignore_errors=True)
            raise IRError(f"the wasi-sdk archive at {archive} does not carry the expected top-level directory")
        unpacked = candidates[0]
    shutil.rmtree(root, ignore_errors=True)
    unpacked.replace(root)
    shutil.rmtree(scratch, ignore_errors=True)
    return root


def clang() -> str:
    """The pinned clang binary path."""
    root = sdk_dir()
    binary = root / "bin" / ("clang.exe" if os.name == "nt" else "clang")
    if not binary.is_file():
        raise IRError(f"the pinned wasi-sdk tree at {root} has no clang binary")
    return str(binary)


def llvm_ar() -> str:
    """The pinned llvm-ar binary path."""
    root = sdk_dir()
    binary = root / "bin" / ("llvm-ar.exe" if os.name == "nt" else "llvm-ar")
    if not binary.is_file():
        raise IRError(f"the pinned wasi-sdk tree at {root} has no llvm-ar binary")
    return str(binary)


def has_wasm_component_ld() -> bool:
    """Whether the pinned sdk ships the component linker (the wasip2/p3 lane)."""
    root = sdk_dir()
    name = "wasm-component-ld.exe" if os.name == "nt" else "wasm-component-ld"
    return (root / "bin" / name).is_file()
