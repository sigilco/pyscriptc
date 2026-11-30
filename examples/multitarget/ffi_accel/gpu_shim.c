/* The stand-in for the external runtime. A real GPU adapter (CUDA,
   TensorRT, ...) keeps these signatures and swaps the bodies for the
   vendor API; the manifest and the program do not change.
   A list crosses the boundary as the runtime's PsSeq handle. */
#include <stdint.h>
#include "ps_rt.h"

double gpuapi_dot(void *a_handle, void *b_handle) {
    PsSeq *a = a_handle;
    PsSeq *b = b_handle;
    int64_t n = ps_seq_len(a);
    double s = 0.0;
    int64_t i = 0;
    while (i < n) {
        double x = 0.0;
        double y = 0.0;
        ps_seq_get(a, i, &x);
        ps_seq_get(b, i, &y);
        s += x * y;
        i += 1;
    }
    return s;
}
