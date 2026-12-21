/* pshashes - the owned hash family: md5, sha1, sha256, sha384, sha512,
blake2b, blake2s, sha3-224/256/384/512, and hmac over all of them.

Pure ISO C99 with no dependency beyond the C library: caller-allocated
streaming contexts, no allocation in the hashing paths (the hmac core
uses malloc for its pads), and a runtime-dispatched SIMD sha256 (x86
SHA-NI, aarch64 SHA2) with a portable fallback everywhere including
wasm32. See README.md for provenance and the vector suite. */

#ifndef PSHASHES_H
#define PSHASHES_H

#include <stddef.h>
#include <stdint.h>

#define PSH_MD5 1
#define PSH_SHA1 2
#define PSH_SHA256 3
#define PSH_SHA384 4
#define PSH_SHA512 5
#define PSH_BLAKE2B 6
#define PSH_BLAKE2S 7
#define PSH_SHA3_224 8
#define PSH_SHA3_256 9
#define PSH_SHA3_384 10
#define PSH_SHA3_512 11

#define PSH_MAX_BLOCK 144
#define PSH_MAX_DIGEST 64

typedef struct PshHash {
    int64_t alg;
    int64_t bs;
    int64_t dlen;
    uint64_t total;
    int64_t filled;
    int64_t done;
    uint32_t st32[8];
    uint64_t st64[8];
    uint64_t sp[25];
    uint64_t t0;
    uint64_t t1;
    uint8_t block[PSH_MAX_BLOCK];
} PshHash;

/* The digest length of an algorithm, or 0 for an unknown id. */
int psh_digest_len(int alg);

/* The hmac block size of an algorithm (the sha3 rows answer their rate),
or 0 for an unknown id. */
int psh_block_len(int alg);

/* Streaming: init a caller-allocated context, fold input, read the digest.
final writes psh_digest_len(alg) bytes into out and is idempotent: a second
read after more update calls answers the same frozen digest. Calling init
or update with an unknown algorithm id is a no-op that final reads as a
zero-length digest. */
void psh_init(PshHash *h, int alg);
void psh_update(PshHash *h, const void *data, size_t n);
void psh_final(PshHash *h, uint8_t *out);

/* One-shot hashing and hmac. out is psh_digest_len(alg) bytes. */
void psh_hash(int alg, const void *data, size_t n, uint8_t *out);
void psh_hmac(int alg, const void *key, size_t kn, const void *msg, size_t mn, uint8_t *out);

#endif
