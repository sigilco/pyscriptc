"""The typed core calling the real OpenMP runtime through --ffi.

libomp is the runtime that owns the thread pool and the SIMD
scheduling the GPU ecosystem's kernels are written against; the
compiler links it and calls its own symbols. Nothing here is a
stand-in, and the compiler never learns about threads: the seam is
the vendor's API, reached through a typed manifest.
"""

import ffi_omp


def main() -> None:
    print("max threads:", ffi_omp.max_threads())
    ffi_omp.set_num_threads(4)
    print("num threads:", ffi_omp.num_threads())


if __name__ == "__main__":
    main()
