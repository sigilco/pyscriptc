/* SPDX-License-Identifier: Apache-2.0 */
/* pyscriptc-crypto OpenSSL thunk.

Strings and bytes arrive as (i64 len, ptr) pairs. Bytes results write the
16-byte PsBuf prefix at the caller-owned out pointer; the emitter derives the
remaining string header fields itself. AES-GCM ciphertext is ciphertext||tag
with a 16 byte tag. */

#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include <openssl/evp.h>
#include <openssl/hmac.h>
#include <openssl/pem.h>
#include <openssl/rand.h>

#include "ps_rt.h"

static void ps_crypto_value_error(const char *message) { ps_raise_cstr(PS_VALUEERROR, message); }

static void ps_crypto_runtime_error(const char *message) { ps_raise_cstr(PS_RUNTIMEERROR, message); }

static int ps_crypto_int_size(int64_t n) { return n >= 0 && n <= INT_MAX; }

extern char *ps_str_backing(int64_t n);

static void ps_crypto_out_bytes(const unsigned char *data, int64_t len, void *outv) {
    PsBuf *out = outv;
    /* The copy escapes as the program bytes value, so it is backing-shaped:
       the caller's counting retains and releases it. Internal scratch stays
       plain and dies inside the call. */
    char *copy = ps_str_backing(len);
    if (len > 0) {
        memcpy(copy, data, (size_t)len);
    }
    copy[len] = '\0';
    out->len = len;
    out->data = copy;
}

void ps_ffi_crypto_random_bytes(int64_t n, void *out) {
    if (!ps_crypto_int_size(n)) {
        ps_crypto_value_error("random_bytes length is out of range");
    }
    unsigned char *buf = malloc((size_t)n + 1);
    if (buf == NULL) {
        abort();
    }
    if (RAND_bytes(buf, (int)n) != 1) {
        free(buf);
        ps_crypto_runtime_error("OpenSSL secure random generation failed");
    }
    ps_crypto_out_bytes(buf, n, out);
    free(buf);
}

static void ps_crypto_hmac_sha256(
    const unsigned char *key,
    int64_t key_len,
    const unsigned char *data,
    int64_t data_len,
    unsigned char out[32]
) {
    unsigned int got = 0;
    if (!ps_crypto_int_size(key_len) || !ps_crypto_int_size(data_len)) {
        ps_crypto_value_error("HKDF input is out of range");
    }
    if (HMAC(EVP_sha256(), key, (int)key_len, data, (size_t)data_len, out, &got) == NULL || got != 32) {
        ps_crypto_runtime_error("OpenSSL HMAC-SHA256 failed");
    }
}

void ps_ffi_crypto_hkdf_sha256(
    int64_t ikm_len,
    const unsigned char *ikm,
    int64_t salt_len,
    const unsigned char *salt,
    int64_t info_len,
    const unsigned char *info,
    int64_t length,
    void *out
) {
    if (length < 0 || length > 255 * 32) {
        ps_crypto_value_error("HKDF-SHA256 length must be between 0 and 8160 bytes");
    }
    if (!ps_crypto_int_size(ikm_len) || !ps_crypto_int_size(salt_len) || !ps_crypto_int_size(info_len)) {
        ps_crypto_value_error("HKDF input is out of range");
    }
    unsigned char zero_salt[32] = {0};
    const unsigned char *salt_key = salt_len > 0 ? salt : zero_salt;
    int64_t salt_key_len = salt_len > 0 ? salt_len : 32;
    unsigned char prk[32];
    ps_crypto_hmac_sha256(salt_key, salt_key_len, ikm, ikm_len, prk);

    unsigned char *okm = malloc((size_t)length + 1);
    if (okm == NULL) {
        abort();
    }
    unsigned char previous[32] = {0};
    int64_t previous_len = 0;
    int64_t produced = 0;
    unsigned int counter = 1;
    while (produced < length) {
        int64_t input_len = previous_len + info_len + 1;
        unsigned char *input = malloc((size_t)input_len);
        if (input == NULL) {
            free(okm);
            abort();
        }
        memcpy(input, previous, (size_t)previous_len);
        memcpy(input + previous_len, info, (size_t)info_len);
        input[input_len - 1] = (unsigned char)counter;
        ps_crypto_hmac_sha256(prk, 32, input, input_len, previous);
        OPENSSL_cleanse(input, (size_t)input_len);
        free(input);
        previous_len = 32;
        int64_t take = length - produced < 32 ? length - produced : 32;
        memcpy(okm + produced, previous, (size_t)take);
        produced += take;
        counter++;
    }
    ps_crypto_out_bytes(okm, length, out);
    OPENSSL_cleanse(okm, (size_t)length);
    OPENSSL_cleanse(prk, sizeof prk);
    OPENSSL_cleanse(previous, sizeof previous);
    free(okm);
}

static const EVP_CIPHER *ps_crypto_gcm_cipher(int64_t key_len) {
    if (key_len == 16) {
        return EVP_aes_128_gcm();
    }
    if (key_len == 24) {
        return EVP_aes_192_gcm();
    }
    if (key_len == 32) {
        return EVP_aes_256_gcm();
    }
    return NULL;
}

static void ps_crypto_check_gcm(int64_t key_len, int64_t nonce_len, int64_t text_len, int64_t aad_len) {
    if (ps_crypto_gcm_cipher(key_len) == NULL) {
        ps_crypto_value_error("AES-GCM key must be 16, 24 or 32 bytes");
    }
    if (nonce_len != 12) {
        ps_crypto_value_error("AES-GCM nonce must be exactly 12 bytes");
    }
    if (!ps_crypto_int_size(text_len) || !ps_crypto_int_size(aad_len)) {
        ps_crypto_value_error("AES-GCM input is out of range");
    }
}

void ps_ffi_crypto_aes_gcm_encrypt(
    int64_t key_len,
    const unsigned char *key,
    int64_t nonce_len,
    const unsigned char *nonce,
    int64_t plaintext_len,
    const unsigned char *plaintext,
    int64_t aad_len,
    const unsigned char *aad,
    void *out
) {
    ps_crypto_check_gcm(key_len, nonce_len, plaintext_len, aad_len);
    EVP_CIPHER_CTX *ctx = EVP_CIPHER_CTX_new();
    unsigned char *buf = malloc((size_t)plaintext_len + 16 + 1);
    if (ctx == NULL || buf == NULL) {
        EVP_CIPHER_CTX_free(ctx);
        free(buf);
        abort();
    }
    int used = 0;
    int final_used = 0;
    int ok = EVP_EncryptInit_ex(ctx, ps_crypto_gcm_cipher(key_len), NULL, NULL, NULL) == 1
        && EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_GCM_SET_IVLEN, 12, NULL) == 1
        && EVP_EncryptInit_ex(ctx, NULL, NULL, key, nonce) == 1
        && EVP_EncryptUpdate(ctx, NULL, &used, aad, (int)aad_len) == 1
        && EVP_EncryptUpdate(ctx, buf, &used, plaintext, (int)plaintext_len) == 1
        && EVP_EncryptFinal_ex(ctx, buf + used, &final_used) == 1
        && EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_GCM_GET_TAG, 16, buf + plaintext_len) == 1;
    EVP_CIPHER_CTX_free(ctx);
    if (!ok || used + final_used != (int)plaintext_len) {
        free(buf);
        ps_crypto_runtime_error("OpenSSL AES-GCM encryption failed");
    }
    ps_crypto_out_bytes(buf, plaintext_len + 16, out);
    free(buf);
}

void ps_ffi_crypto_aes_gcm_decrypt(
    int64_t key_len,
    const unsigned char *key,
    int64_t nonce_len,
    const unsigned char *nonce,
    int64_t ciphertext_len,
    const unsigned char *ciphertext,
    int64_t aad_len,
    const unsigned char *aad,
    void *out
) {
    ps_crypto_check_gcm(key_len, nonce_len, ciphertext_len, aad_len);
    if (ciphertext_len < 16) {
        ps_crypto_value_error("AES-GCM ciphertext must carry the 16 byte tag");
    }
    int64_t plaintext_len = ciphertext_len - 16;
    EVP_CIPHER_CTX *ctx = EVP_CIPHER_CTX_new();
    unsigned char *buf = malloc((size_t)plaintext_len + 1);
    if (ctx == NULL || buf == NULL) {
        EVP_CIPHER_CTX_free(ctx);
        free(buf);
        abort();
    }
    int used = 0;
    int final_used = 0;
    int init_ok = EVP_DecryptInit_ex(ctx, ps_crypto_gcm_cipher(key_len), NULL, NULL, NULL) == 1
        && EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_GCM_SET_IVLEN, 12, NULL) == 1
        && EVP_DecryptInit_ex(ctx, NULL, NULL, key, nonce) == 1
        && EVP_DecryptUpdate(ctx, NULL, &used, aad, (int)aad_len) == 1
        && EVP_DecryptUpdate(ctx, buf, &used, ciphertext, (int)plaintext_len) == 1
        && EVP_CIPHER_CTX_ctrl(ctx, EVP_CTRL_GCM_SET_TAG, 16, (void *)(ciphertext + plaintext_len)) == 1;
    int final_ok = init_ok ? EVP_DecryptFinal_ex(ctx, buf + used, &final_used) : 0;
    EVP_CIPHER_CTX_free(ctx);
    if (!init_ok) {
        free(buf);
        ps_crypto_runtime_error("OpenSSL AES-GCM decryption failed");
    }
    if (!final_ok) {
        free(buf);
        ps_crypto_value_error("AES-GCM authentication failed");
    }
    ps_crypto_out_bytes(buf, plaintext_len, out);
    OPENSSL_cleanse(buf, (size_t)plaintext_len);
    free(buf);
}

static EVP_PKEY *ps_crypto_pem_key(const unsigned char *pem, int64_t pem_len, int private_key, int expected_type) {
    if (!ps_crypto_int_size(pem_len)) {
        ps_crypto_value_error("PEM key is out of range");
    }
    BIO *bio = BIO_new_mem_buf(pem, (int)pem_len);
    if (bio == NULL) {
        ps_crypto_runtime_error("OpenSSL key decoding failed");
    }
    EVP_PKEY *key = private_key ? PEM_read_bio_PrivateKey(bio, NULL, NULL, NULL) : PEM_read_bio_PUBKEY(bio, NULL, NULL, NULL);
    BIO_free(bio);
    if (key == NULL) {
        ps_crypto_value_error(private_key ? "invalid private key PEM" : "invalid public key PEM");
    }
    if (EVP_PKEY_id(key) != expected_type) {
        EVP_PKEY_free(key);
        ps_crypto_value_error(private_key ? "private key has the wrong algorithm" : "public key has the wrong algorithm");
    }
    return key;
}

static void ps_crypto_sign_sha256_impl(
    int64_t pem_len,
    const unsigned char *pem,
    int64_t message_len,
    const unsigned char *message,
    void *out,
    int expected_type
) {
    if (!ps_crypto_int_size(message_len)) {
        ps_crypto_value_error("signed message is out of range");
    }
    EVP_PKEY *key = ps_crypto_pem_key(pem, pem_len, 1, expected_type);
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    size_t sig_len = 0;
    unsigned char *sig = NULL;
    int ok = ctx != NULL && EVP_DigestSignInit(ctx, NULL, EVP_sha256(), NULL, key) == 1
        && EVP_DigestSignUpdate(ctx, message, (size_t)message_len) == 1
        && EVP_DigestSignFinal(ctx, NULL, &sig_len) == 1;
    if (ok) {
        sig = malloc(sig_len + 1);
        ok = sig != NULL && EVP_DigestSignFinal(ctx, sig, &sig_len) == 1 && sig_len <= INT_MAX;
    }
    EVP_MD_CTX_free(ctx);
    EVP_PKEY_free(key);
    if (!ok) {
        free(sig);
        ps_crypto_runtime_error("OpenSSL SHA-256 signing failed");
    }
    ps_crypto_out_bytes(sig, (int64_t)sig_len, out);
    OPENSSL_cleanse(sig, sig_len);
    free(sig);
}

static int64_t ps_crypto_verify_sha256_impl(
    int64_t pem_len,
    const unsigned char *pem,
    int64_t message_len,
    const unsigned char *message,
    int64_t signature_len,
    const unsigned char *signature,
    int expected_type
) {
    if (!ps_crypto_int_size(message_len) || !ps_crypto_int_size(signature_len)) {
        ps_crypto_value_error("signature input is out of range");
    }
    EVP_PKEY *key = ps_crypto_pem_key(pem, pem_len, 0, expected_type);
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    int ok = ctx != NULL && EVP_DigestVerifyInit(ctx, NULL, EVP_sha256(), NULL, key) == 1
        && EVP_DigestVerifyUpdate(ctx, message, (size_t)message_len) == 1;
    int verdict = ok ? EVP_DigestVerifyFinal(ctx, signature, (size_t)signature_len) : -1;
    EVP_MD_CTX_free(ctx);
    EVP_PKEY_free(key);
    if (verdict < 0) {
        ps_crypto_runtime_error("OpenSSL SHA-256 verification failed");
    }
    return verdict == 1 ? 1 : 0;
}

void ps_ffi_crypto_rsa_sign_sha256(int64_t pem_len, const unsigned char *pem, int64_t message_len, const unsigned char *message, void *out) {
    ps_crypto_sign_sha256_impl(pem_len, pem, message_len, message, out, EVP_PKEY_RSA);
}

int64_t ps_ffi_crypto_rsa_verify_sha256(
    int64_t pem_len,
    const unsigned char *pem,
    int64_t message_len,
    const unsigned char *message,
    int64_t signature_len,
    const unsigned char *signature
) {
    return ps_crypto_verify_sha256_impl(pem_len, pem, message_len, message, signature_len, signature, EVP_PKEY_RSA);
}

void ps_ffi_crypto_ecdsa_sign_sha256(int64_t pem_len, const unsigned char *pem, int64_t message_len, const unsigned char *message, void *out) {
    ps_crypto_sign_sha256_impl(pem_len, pem, message_len, message, out, EVP_PKEY_EC);
}

int64_t ps_ffi_crypto_ecdsa_verify_sha256(
    int64_t pem_len,
    const unsigned char *pem,
    int64_t message_len,
    const unsigned char *message,
    int64_t signature_len,
    const unsigned char *signature
) {
    return ps_crypto_verify_sha256_impl(pem_len, pem, message_len, message, signature_len, signature, EVP_PKEY_EC);
}
