/* The runtime binding of the vendored pshashes library: the PsBuf digest
boxes, the streaming Hash record the generated code talks to, and the
hexdigest formatting. The primitives, the streaming machinery and the hmac
core live in src/pyscriptc/vendor/pyscriptc-hashes/. */

#include "ps_rt.h"
#include "ps_rc.h"
#include "../vendor/pyscriptc-hashes/include/pshashes.h"

/* The implementation rides this translation unit: every runtime consumer
(the driver, the library builds, the runtime packs, the wasm and mobile
smokes) compiles ps_hash.c already, so the vendored primitives link with no
new link-surface shape. */
#include "../vendor/pyscriptc-hashes/src/pshashes.c"

#include <stdlib.h>
#include <string.h>

/* The generated code talks to the PsHash record through the ABI rows; the
core streaming state is the library context, embedded by value. */

typedef struct PsHash {
    PshHash core;
} PsHash;

PsHash *ps_hash_new(int64_t alg) {
    PsHash *h = ps_alloc((int64_t)sizeof(PsHash));
    psh_init(&h->core, (int)alg);
    return h;
}

void ps_hash_update_ctx(PsHash *h, int64_t n, char *p) {
    if (n <= 0) {
        return;
    }
    psh_update(&h->core, p, (size_t)n);
}

void ps_hash_update(PsHash *h, int64_t n, char *p) { ps_hash_update_ctx(h, n, p); }

void ps_hash_final(PsHash *h, PsBuf *out) {
    int64_t n = h->core.dlen;
    uint8_t bytes[PSH_MAX_DIGEST];
    psh_final(&h->core, bytes);
    ps_buf_copy(out, (const char *)bytes, n);
}

void ps_hash_digest_ctx(PsHash *h, PsBuf *out) { ps_hash_final(h, out); }

void ps_hash_hex(PsBuf *h, PsBuf *out) {
    static const char *hexd = "0123456789abcdef";
    /* The hex text escapes as the program's str: backing from birth. */
    char *q = ps_str_backing(h->len * 2);
    if (q == NULL) {
        abort();
    }
    for (int64_t i = 0; i < h->len; i++) {
        unsigned char c = (unsigned char)h->data[i];
        q[i * 2] = hexd[c >> 4];
        q[i * 2 + 1] = hexd[c & 15];
    }
    out->data = q;
    out->len = h->len * 2;
}

void ps_hash_hexdigest(PsHash *h, PsBuf *out) {
    PsBuf raw;
    ps_hash_final(h, &raw);
    ps_hash_hex(&raw, out);
    ps_str_release(raw.data);
}

void ps_hash_digest(PsBuf *h, PsBuf *out) { ps_buf_copy(out, h->data, h->len); }

/* The one-shot exports the hmac runtime unit links against. */

static PsBuf *ps_box_digest(int64_t alg, int64_t n, char *p) {
    uint8_t bytes[PSH_MAX_DIGEST];
    psh_hash((int)alg, p, (size_t)n, bytes);
    int64_t len = psh_digest_len((int)alg);
    PsBuf *box = ps_alloc((int64_t)sizeof(PsBuf));
    ps_buf_copy(box, (const char *)bytes, len);
    return box;
}

PsBuf *ps_hash_md5(int64_t n, char *p) { return ps_box_digest(1, n, p); }
PsBuf *ps_hash_sha1(int64_t n, char *p) { return ps_box_digest(2, n, p); }
PsBuf *ps_hash_sha256(int64_t n, char *p) { return ps_box_digest(3, n, p); }
PsBuf *ps_hash_sha384(int64_t n, char *p) { return ps_box_digest(4, n, p); }
PsBuf *ps_hash_sha512(int64_t n, char *p) { return ps_box_digest(5, n, p); }
PsBuf *ps_hash_blake2b(int64_t n, char *p) { return ps_box_digest(6, n, p); }
PsBuf *ps_hash_blake2s(int64_t n, char *p) { return ps_box_digest(7, n, p); }
PsBuf *ps_hash_sha3_224(int64_t n, char *p) { return ps_box_digest(8, n, p); }
PsBuf *ps_hash_sha3_256(int64_t n, char *p) { return ps_box_digest(9, n, p); }
PsBuf *ps_hash_sha3_384(int64_t n, char *p) { return ps_box_digest(10, n, p); }
PsBuf *ps_hash_sha3_512(int64_t n, char *p) { return ps_box_digest(11, n, p); }
