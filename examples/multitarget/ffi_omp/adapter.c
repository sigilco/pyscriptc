/* The FFI adapter unit for the real OpenMP runtime (libomp). The
   library is libomp itself (libs = ["omp"]); this file is only the
   marshalling glue the manifest needs, and it is deliberately thin:
   the runtime's own API takes and returns plain scalars, so no
   marshalling is needed at all beyond the ABI spelling the manifest
   declares. The point of the example is the shape of the seam (vendor
   headers, vendor library, typed py signatures over the vendor's own
   symbols), not the amount of C.
   A GPU adapter has exactly this shape: the CUDA driver API or
   TensorRT in the rows, the vendor's headers on the include path, the
   vendor's library on libs. */
#include <stdint.h>
#include <omp.h>
#include "ps_rt.h"

int64_t ps_ffi_omp_max_threads(void) { return (int64_t)omp_get_max_threads(); }
int64_t ps_ffi_omp_num_threads(void) { return (int64_t)omp_get_num_threads(); }
void ps_ffi_omp_set_num_threads(int64_t n) { omp_set_num_threads((int)n); }
double ps_ffi_omp_wtime(void) { return omp_get_wtime(); }
