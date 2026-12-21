# pyscriptc-hashes

The owned hash family: md5, sha1, sha256, sha384, sha512, blake2b, blake2s,
sha3-224/256/384/512, and hmac over all of them. Pure ISO C99, no dependency
beyond the C library, no allocation in the hashing paths, wasm32-clean.

## Why owned

The distribution contract is zero-dependency static binaries for every
target triple plus wasm32 for the browser kernel. libcrypto has no wasm32
lane, costs +4.35MB per statically linked binary even for sha256-only use
(the OpenSSL 3.x provider architecture defeats dead-stripping), and its
Configure/make build system does not cross-compile under zig cc. The
measurements behind the decision are on pyscriptc issue #2370.

## Specifications

| algorithm | spec |
|---|---|
| md5 | RFC 1321 |
| sha1, sha224/256/384/512 | FIPS 180-4 |
| blake2b, blake2s | RFC 7693 |
| sha3 family | FIPS 202 |
| hmac | RFC 2104 |

The sha256 compression runtime-dispatches to x86 SHA-NI or aarch64 SHA2
when the hardware offers it, with the portable path otherwise. Set
`PYSC_SHA_PORTABLE` to force the portable path.

## Correctness

`vectors/pshashes_kat.c` is the known-answer suite generated from the
CPython hashlib oracle: every algorithm at every block- and rate-boundary
size, one-shot and streaming in odd-sized pieces, plus hmac rows. Run it:

```
cc -O2 src/pshashes.c vectors/pshashes_kat.c -o /tmp/pshashes_kat && /tmp/pshashes_kat
```

`bench/pshashes_bench.c` measures one-shot throughput per algorithm:

```
cc -O2 src/pshashes.c bench/pshashes_bench.c -o /tmp/pshashes_bench && /tmp/pshashes_bench
```

## API

Single header `include/pshashes.h`, single translation unit
`src/pshashes.c`. Caller-allocated streaming contexts (`PshHash` is plain
data, trivially copyable), one-shot `psh_hash`, `psh_hmac`. Unknown
algorithm ids degrade to zero-length digests rather than crashing.

## Versioning

The package versions with the pyscriptc runtime that vendors it; the
algorithm implementations themselves are spec-pinned and do not drift.
Changes land through the pyscriptc monorepo with the vector suite green.
