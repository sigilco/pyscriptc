# ffi_omp: the seam against the real OpenMP runtime

The manifest links the real libomp (`libs = ["omp"]`, `lib_dirs` and
`include_dirs` name the Homebrew install) and binds its own symbols:
`omp_get_max_threads`, `omp_get_num_threads`, `omp_set_num_threads`,
`omp_get_wtime`. The adapter C is only the ABI spelling the manifest
declares; the thread pool, the scheduling and the timing are the
library's. Nothing here is a stand-in.

Build and run from the repo root:

    uv run pyscriptc compile examples/multitarget/ffi_omp/kern.py \
        --ffi examples/multitarget/ffi_omp/ffi.toml --emit bin --run

Expected output (the numbers are the host's real thread count):

    max threads: 10
    num threads: 1

Linux spelling of the paths: `apt install libomp-dev` (Debian/Ubuntu)
or `dnf install libomp` (Fedora) puts the library in the default
search path, so `lib_dirs` and `include_dirs` can be dropped and the
manifest is just `libs = ["omp"]`.
