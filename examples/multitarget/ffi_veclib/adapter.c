/* The FFI adapter unit for Apple Accelerate (vDSP), the platform's
   vector library. On macOS the library is the real one (the framework
   Accelerate on the link line); other platforms use the scalar fallback
   so the conformance program still links. This file is the marshalling
   glue the manifest needs: the runtime's PsSeq handles carry tagged 8-byte
   slots, so the adapter copies the slots into the float arrays vDSP
   wants and copies the result back into a fresh sequence. The library
   does the vector work. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#ifdef __APPLE__
#include <Accelerate/Accelerate.h>
#endif
#include "ps_rt.h"

/* The float payload of one list slot. The runtime's list slot is 8
   bytes wide and holds the double for a float list, so the copy is a
   reinterpret of the slot as a double. */
static double slot_double(const PsSeq *s, int64_t i) {
    double cell = 0.0;
    ps_seq_get((PsSeq *)s, i, &cell);
    return cell;
}

/* A fresh sequence of n float slots, widened back to Python doubles. */
static PsSeq *seq_of_floats(const float *values, int64_t n) {
    PsSeq *out = ps_seq_new((int64_t)sizeof(double), 0);
    for (int64_t i = 0; i < n; i++) {
        double cell = (double)values[i];
        ps_seq_push(out, &cell);
    }
    return out;
}

/* vmul(a, b) -> list[float]: the elementwise product, computed by the
   library's vDSP_vmul over the SIMD units of the host CPU. */
void *ps_ffi_veclib_vmul(void *a_handle, void *b_handle) {
    PsSeq *a = a_handle;
    PsSeq *b = b_handle;
    int64_t n = ps_seq_len(a);
    if (ps_seq_len(b) != n) {
        ps_raise_cstr(PS_VALUEERROR, "ffi_veclib: vmul needs two lists of the same length.");
    }
    float *fa = (float *)malloc((size_t)(n > 0 ? n : 1) * sizeof(float));
    float *fb = (float *)malloc((size_t)(n > 0 ? n : 1) * sizeof(float));
    float *fc = (float *)malloc((size_t)(n > 0 ? n : 1) * sizeof(float));
    for (int64_t i = 0; i < n; i++) {
        fa[i] = (float)slot_double(a, i);
        fb[i] = (float)slot_double(b, i);
    }
#ifdef __APPLE__
    vDSP_vmul(fa, 1, fb, 1, fc, 1, (vDSP_Length)n);
#else
    for (int64_t i = 0; i < n; i++) {
        fc[i] = fa[i] * fb[i];
    }
#endif
    PsSeq *out = seq_of_floats(fc, n);
    free(fa);
    free(fb);
    free(fc);
    return out;
}

/* sum(a) -> float: the library's vDSP_sve, the vector sum. */
double ps_ffi_veclib_sum(void *a_handle) {
    PsSeq *a = a_handle;
    int64_t n = ps_seq_len(a);
    float *fa = (float *)malloc((size_t)(n > 0 ? n : 1) * sizeof(float));
    for (int64_t i = 0; i < n; i++) {
        fa[i] = (float)slot_double(a, i);
    }
    float total = 0.0f;
#ifdef __APPLE__
    vDSP_sve(fa, 1, &total, (vDSP_Length)n);
#else
    for (int64_t i = 0; i < n; i++) {
        total += fa[i];
    }
#endif
    free(fa);
    return (double)total;
}
