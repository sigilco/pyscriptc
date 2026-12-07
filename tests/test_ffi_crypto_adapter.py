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
        "rsa_sign_sha256",
        "rsa_verify_sha256",
        "ecdsa_sign_sha256",
        "ecdsa_verify_sha256",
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

SIGN_DEMO = """import pyscriptc_crypto

RSA_PRIVATE: bytes = b'''-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDAgQ+K01ONSt5p
mGGw19ElopyCUI8FbMRwK3TKV3XJruzToZPV4ZT0AAtqyHOLS3X6mcD5b4XIGvpg
SFK0f8+yu7opkHkkqGr7CvaJEMM1v7yhUmbG/zxrnV//kiyN72vQ1SdcJ5OQYHKO
pKNF0IqrG8IMY3f74hCxsX17Bx3+VnVAs1WWXzhneeEZTL5Rwp5qHxnHhna/OQzg
sI035VmSDy6fbUWJXr6HoJ26gPgohueDRAV+axpNHhZ7TuW0vgKQzx1MqGsnys0j
gzs0iq5Kse+uNl39zd9tDW93na2uk8sGdgNsQxVPuBPUNQHVZDpRqpxME+VwN3sf
oIGNu1ERAgMBAAECggEAAKIVXhtq3lsTtB84V0/ig5wq09HP/vFbRRHQhRyZWRVu
lTWGQrjNvGI8oEPfxrC1qMXdK//18wWc+JNAGP9PlyF2lfwCCsVRAdC+HeDqZR2B
u/2uDLt2IaQP5sm8vW4Eg4vpJfkQC1ub9fUhAzSjdcj8ZjZ2WBjpZHbHToi/DHWP
Vbx91BDwzlIkJkGsq8JNceftJIT4xGVHu2vZN6OB94w/CvO9yU91k32DzyPFp9f/
wlwPwN6XSpYl12f5CTVVcy3uLg46Q51drN2jvVDmJBYxeMx9XpM13gDwviEl8Z5N
N0MBG9kJZSKKd+PTqk2HjYptkizxlre67gMOn5r+wQKBgQDYoElaBmFiqMVehm/X
UeTS52iOtqLZbuQ9dDFCN1DNqCz6T3dF/V/0KX0sacwi5j5+U+V/bk5zgccmE6IA
9fD+pxesRQvbZK/Rx2qI3TRc9U9G46IVD2ZpDejHObZIXoTVG9DXSgLiwEHCPd7d
WjalkF4sjQiHmyOKVoq2v4k00QKBgQDjfl4UI1aw0qcvHw1BAuIyOiVkZBicp6BU
wX4uCxe9n1oGv1i+t2ACQZeilbNm26V2dV2lrP6cs+friFFSfQYETSkwAVAfJ267
HZFkWJMlYdJlPFgO9KCFw2Qzoq4T9mty+aqplWOQVscUxtZHbeg7ji1mU/8mtgak
tbwzo3BoQQKBgD/eyqHTfcU0E7VyF+m5iKkyd56UdOF9E6iW6KsoWhe4/UH0SiuF
sFPyI6kDrJ+hmU1v+Rugb1sZKZmtcjesTBkZNR6i4QMX5csJa/zck8LQxUYWecSR
3NUet8J93qPp0mpvIB1KAh3PJ9RYn6xOHAymy02Ba8Fn2YvBRnbpdE/xAoGBANND
HiD7dF0/MwzafFd8Uw0r3F+vaP/J12X+Tqx5lrF804Din4p1Bs7xlNziwrjpj25D
rhTWY5iopd6gOE0vV7AU7APtpDdaSkWwPr3+V5/miRmEgY5Z9NxjyKD/GUPmmoAq
hSd5WP3I6JZN1N5+naT48wZNSOztK5w4PS+DPzdBAoGATq1s+0pY29asBhajvz6A
T6B18xTuD54SvmIoylAOiYYF6L8ahqLFiN0MdOuV9eji3xnsinbwQmkFDf3nTU3N
BC30e2BMoEKsrkimJf7wqVoiFhaXMTjpDlzY0niRGRBhGtMTCP5GWLB+r7IIR0cD
tn3vmeKc4U3PagOvbYCV1D0=
-----END PRIVATE KEY-----
'''
RSA_PUBLIC: bytes = b'''-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAwIEPitNTjUreaZhhsNfR
JaKcglCPBWzEcCt0yld1ya7s06GT1eGU9AALashzi0t1+pnA+W+FyBr6YEhStH/P
sru6KZB5JKhq+wr2iRDDNb+8oVJmxv88a51f/5Isje9r0NUnXCeTkGByjqSjRdCK
qxvCDGN3++IQsbF9ewcd/lZ1QLNVll84Z3nhGUy+UcKeah8Zx4Z2vzkM4LCNN+VZ
kg8un21FiV6+h6CduoD4KIbng0QFfmsaTR4We07ltL4CkM8dTKhrJ8rNI4M7NIqu
SrHvrjZd/c3fbQ1vd52trpPLBnYDbEMVT7gT1DUB1WQ6UaqcTBPlcDd7H6CBjbtR
EQIDAQAB
-----END PUBLIC KEY-----
'''
EC_PRIVATE: bytes = b'''-----BEGIN EC PRIVATE KEY-----
MHcCAQEEIPKdgiLsno/fpubFNE93EgM88u77FfkvdMh/XVE2RVsroAoGCCqGSM49
AwEHoUQDQgAEe5rvVbsJ2/MThrTCfmZbAnFo8nSk5voxfl8TUBn5VJXkUmtkJdus
EYXgECMiZVNFedlcaQ+d+t6Qrh8WNL7gMQ==
-----END EC PRIVATE KEY-----
'''
EC_PUBLIC: bytes = b'''-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEe5rvVbsJ2/MThrTCfmZbAnFo8nSk
5voxfl8TUBn5VJXkUmtkJdusEYXgECMiZVNFedlcaQ+d+t6Qrh8WNL7gMQ==
-----END PUBLIC KEY-----
'''


def main() -> None:
    message: bytes = b'hermes auth receipt'
    rsa_sig: bytes = pyscriptc_crypto.rsa_sign_sha256(RSA_PRIVATE, message)
    print('rsa', len(rsa_sig), pyscriptc_crypto.rsa_verify_sha256(RSA_PUBLIC, message, rsa_sig))
    print('rsa-wrong', pyscriptc_crypto.rsa_verify_sha256(RSA_PUBLIC, message + b'!', rsa_sig))
    ec_sig: bytes = pyscriptc_crypto.ecdsa_sign_sha256(EC_PRIVATE, message)
    print('ecdsa', len(ec_sig) > 0, pyscriptc_crypto.ecdsa_verify_sha256(EC_PUBLIC, message, ec_sig))
    print('ecdsa-wrong', pyscriptc_crypto.ecdsa_verify_sha256(EC_PUBLIC, message + b'!', ec_sig))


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
def test_rsa_and_ecdsa_signatures_compile_link_and_verify(tmp_path: Path) -> None:
    binary = _build(tmp_path, SIGN_DEMO)
    ran = subprocess.run([binary], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    lines = ran.stdout.splitlines()
    assert lines[0].startswith("rsa 256 1")
    assert lines[1] == "rsa-wrong 0"
    assert lines[2] == "ecdsa True 1"
    assert lines[3] == "ecdsa-wrong 0"


@needs_clang
@needs_openssl
def test_crypto_validation_and_authentication_errors(tmp_path: Path) -> None:
    binary = _build(tmp_path, FAILURE_DEMO)
    ran = subprocess.run([binary], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "key AES-GCM key must be 16, 24 or 32 bytes\ntag AES-GCM authentication failed\n"
