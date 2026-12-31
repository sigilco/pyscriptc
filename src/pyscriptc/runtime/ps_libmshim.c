/* The system libm shim (issue #2104).

   The zig compiler-rt archive pulls its own exp/log/log2/log10/sin/cos/tan
   into every binary, because the int128 division builtins ride the same
   coarse archive members. Those implementations differ from the system
   libm by ulps - exp(1.0) answers one ulp high, log10 diverges on several
   inputs - and the oracle of the math module is the system libm: CPython
   computes through it, so every divergence is a wrong answer against the
   reference interpreter.

   The shim is the strong definition of each affected function. The strong
   definition wins the static link resolution over the archive copy, and
   the body forwards to the system libm resolved out of libm.so.6 itself,
   so the answer is the oracle's own bit pattern by construction. The
   binary already links libm.so.6 dynamically (the driver passes -lm), so
   the dlopen cannot fail in practice; the cache write is a benign race
   since every thread writes the same pointer.

   Linux glibc only: a wasm build has no system libm at all (compiler-rt
   is the honest implementation there), a musl build is statically linked
   so dlopen cannot reach a system libm, and the macOS water is the
   platform libm question tracked in #2104. The float-width variants are
   deliberately not shimmed: their oracle is the ndarray module's numpy
   water, not glibc, which is a separate analysis. */

#if defined(__linux__) && !defined(__wasm__)

/* `__GLIBC__` comes in through the target C library's own headers, so the
   include precedes the guard. On musl this translation unit is empty: the
   strong symbols must not override the static libm there. */
#include <dlfcn.h>

#if defined(__GLIBC__)

static void *ps_libm_handle(void) {
    static void *handle = 0;
    if (!handle) {
        handle = dlopen("libm.so.6", RTLD_NOW | RTLD_LOCAL);
        if (!handle) {
            handle = dlopen("libc.so.6", RTLD_NOW | RTLD_LOCAL);
        }
    }
    return handle;
}

typedef double (*ps_libm_unary)(double);

static ps_libm_unary ps_libm_lookup(const char *name) {
    void *handle = ps_libm_handle();
    if (!handle) {
        return 0;
    }
    return (ps_libm_unary)dlsym(handle, name);
}

#define PS_LIBM_SHIM(fname)                                  \
    double fname(double x) {                                 \
        static ps_libm_unary real = 0;                       \
        if (!real) {                                         \
            real = ps_libm_lookup(#fname);                   \
        }                                                    \
        return real(x);                                      \
    }

PS_LIBM_SHIM(exp)
PS_LIBM_SHIM(log)
PS_LIBM_SHIM(log2)
PS_LIBM_SHIM(log10)
PS_LIBM_SHIM(sin)
PS_LIBM_SHIM(cos)
PS_LIBM_SHIM(tan)

#endif /* __GLIBC__ */

#endif /* __linux__ && !__wasm__ */
