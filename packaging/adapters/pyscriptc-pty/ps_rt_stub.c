/* ps_rt stub for the ctypes twin's shared-library build.
 *
 * The twin .so exists so CPython can drive the shim entries; the ps_abi
 * entries ride along in the same translation unit and reference
 * ps_buf_copy, which the full pyscriptc runtime normally provides.
 * Linking ps_rt.c wholesale drags the runtime's internal graph in as
 * undefined symbols, so the twin build uses this stub instead: the
 * correct small implementation of the one symbol the adapter objects
 * reference. The ps_abi entries are dead code in the twin; the compiled
 * world links the real runtime, never this file.
 */

#include <stdlib.h>
#include <string.h>
#include "ps_rt.h"

void ps_buf_copy(PsBuf *out, const char *p, int64_t n) {
    char *q = (char *)malloc((size_t)n + 1);
    if (n > 0) {
        memcpy(q, p, (size_t)n);
    }
    q[n] = 0;
    out->len = n;
    out->data = q;
}
