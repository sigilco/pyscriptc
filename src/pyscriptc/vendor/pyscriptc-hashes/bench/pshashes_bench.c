/* pshashes throughput bench: one-shot hashing of a 100MB buffer per
algorithm, best of three, megabytes per second. */

#include "../include/pshashes.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

int main(void) {
    static const struct {
        const char *name;
        int alg;
    } algs[] = {
        {"md5", PSH_MD5}, {"sha1", PSH_SHA1}, {"sha256", PSH_SHA256}, {"sha384", PSH_SHA384},
        {"sha512", PSH_SHA512}, {"blake2b", PSH_BLAKE2B}, {"blake2s", PSH_BLAKE2S},
        {"sha3_224", PSH_SHA3_224}, {"sha3_256", PSH_SHA3_256}, {"sha3_384", PSH_SHA3_384},
        {"sha3_512", PSH_SHA3_512},
    };
    size_t n = 100 * 1000 * 1000;
    uint8_t *buf = malloc(n);
    if (buf == NULL) {
        return 1;
    }
    memset(buf, 'x', n);
    uint8_t out[PSH_MAX_DIGEST];
    for (size_t a = 0; a < sizeof(algs) / sizeof(algs[0]); a++) {
        double best = 0.0;
        for (int trial = 0; trial < 3; trial++) {
            struct timespec t0, t1;
            clock_gettime(CLOCK_MONOTONIC, &t0);
            psh_hash(algs[a].alg, buf, n, out);
            clock_gettime(CLOCK_MONOTONIC, &t1);
            double dt = (double)(t1.tv_sec - t0.tv_sec) + (double)(t1.tv_nsec - t0.tv_nsec) / 1e9;
            if (best == 0.0 || dt < best) {
                best = dt;
            }
        }
        printf("%-9s %8.1f MB/s\n", algs[a].name, (double)n / 1e6 / best);
    }
    free(buf);
    return 0;
}
