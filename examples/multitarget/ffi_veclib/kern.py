"""The typed core calling the real Accelerate (vDSP) library through --ffi.

The library is the platform's own vector/SIMD implementation, the one
the platform's ML stacks are built on; the compiler links it and calls
its symbols through a typed manifest. Nothing here is a stand-in, and
the compiler never learns about SIMD: the seam is the vendor's API.
"""

import ffi_veclib


def main() -> None:
    a: list[float] = [1.0, 2.0, 3.0, 4.0]
    b: list[float] = [5.0, 6.0, 7.0, 8.0]
    print("vmul:", ffi_veclib.vmul(a, b))
    print("sum:", ffi_veclib.sum(a))


if __name__ == "__main__":
    main()
