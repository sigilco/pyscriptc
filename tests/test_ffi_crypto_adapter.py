"""The pyscriptc-crypto OpenSSL adapter: manifest and primitive vectors."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from pyscriptc.emit.llvm import emit_llvm, link_binary
from pyscriptc.ffi_manifest import load_manifest
from pyscriptc.lower import lower_source
from pyscriptc.stdlib_queue import ffi_modules

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "packaging" / "adapters" / "pyscriptc-crypto"


def _openssl_headers() -> bool:
    return any(
        (Path(root) / "openssl" / "evp.h").is_file()
        for root in (
            "/usr/include",
            "/opt/homebrew/opt/openssl@3/include",
            "/usr/local/opt/openssl@3/include",
        )
    )


needs_openssl = pytest.mark.skipif(not _openssl_headers(), reason="needs OpenSSL development headers")
needs_clang = pytest.mark.skipif(shutil.which("clang") is None, reason="needs clang")


def test_manifest_validates_under_load_manifest() -> None:
    manifest = load_manifest(ADAPTER / "ffi.toml")
    assert manifest.module == "pyscriptc_crypto"
    assert manifest.libs == ("crypto",)
    assert {fn.name for fn in manifest.functions} == {
        "random_bytes",
        "hkdf_sha256",
        "aes_gcm_encrypt",
        "aes_gcm_decrypt",
    }
    assert [p.name for p in manifest.unit_paths()] == ["ps_ffi_crypto.c"]


def test_every_abi_symbol_is_defined_by_the_thunk() -> None:
    manifest = tomllib.loads((ADAPTER / "ffi.toml").read_text(encoding="utf-8"))
    source = (ADAPTER / "ps_ffi_crypto.c").read_text(encoding="utf-8")
    for fn in manifest["fn"]:
        assert f" {fn['abi']}(" in source, fn["abi"]


VECTOR_DEMO = """import binascii
import pyscriptc_crypto


def main() -> None:
    key: bytes = binascii.unhexlify('00000000000000000000000000000000')
    nonce: bytes = binascii.unhexlify('000000000000000000000000')
    pt: bytes = binascii.unhexlify('00000000000000000000000000000000')
    ct: bytes = pyscriptc_crypto.aes_gcm_encrypt(key, nonce, pt, b'')
    print(binascii.hexlify(ct))
    print(binascii.hexlify(pyscriptc_crypto.aes_gcm_decrypt(key, nonce, ct, b'')))
    ikm: bytes = b'\\x0b' * 22
    salt: bytes = binascii.unhexlify('000102030405060708090a0b0c')
    info: bytes = binascii.unhexlify('f0f1f2f3f4f5f6f7f8f9')
    print(binascii.hexlify(pyscriptc_crypto.hkdf_sha256(ikm, salt, info, 42)))
    print(len(pyscriptc_crypto.random_bytes(4)))


main()
"""

FAILURE_DEMO = """import pyscriptc_crypto


def main() -> None:
    try:
        pyscriptc_crypto.aes_gcm_encrypt(b'bad', b'0' * 12, b'x', b'')
    except ValueError as exc:
        print('key', str(exc))
    key: bytes = b'0' * 16
    nonce: bytes = b'1' * 12
    ct: bytes = pyscriptc_crypto.aes_gcm_encrypt(key, nonce, b'x', b'')
    try:
        pyscriptc_crypto.aes_gcm_decrypt(key, nonce, ct, b'wrong aad')
    except ValueError as exc:
        print('tag', str(exc))


main()
"""


def _build(tmp_path: Path, source: str) -> Path:
    manifest = load_manifest(ADAPTER / "ffi.toml")
    with ffi_modules([manifest]):
        module = lower_source(source, "crypto_demo.py")
    assert module["fences"] == [], [fence["message"] for fence in module["fences"]]
    ll = tmp_path / "program.ll"
    ll.write_text(emit_llvm(module, standalone=True), encoding="utf-8")
    binary = tmp_path / "program"
    link_binary(
        ll,
        binary,
        compile_units=manifest.compile_units(),
        include_dirs=manifest.include_dir_list(),
        link_flags=manifest.link_flags(),
    )
    return binary


@needs_clang
@needs_openssl
def test_crypto_vectors_compile_link_and_run(tmp_path: Path) -> None:
    binary = _build(tmp_path, VECTOR_DEMO)
    ran = subprocess.run([binary], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == (
        "b'0388dace60b6a392f328c2b971b2fe78ab6e47d42cec13bdf53a67b21257bddf'\n"
        "b'00000000000000000000000000000000'\n"
        "b'3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865'\n"
        "4\n"
    )


@needs_clang
@needs_openssl
def test_crypto_validation_and_authentication_errors(tmp_path: Path) -> None:
    binary = _build(tmp_path, FAILURE_DEMO)
    ran = subprocess.run([binary], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "key AES-GCM key must be 16, 24 or 32 bytes\ntag AES-GCM authentication failed\n"
