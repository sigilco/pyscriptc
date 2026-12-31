# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Narrowed from CPython 3.14.9 `test_float.py::test_large_n` to the
in-range integer ndigits spellings this lane lowers. The rows spelling the
out-of-range bigint `2**100` stay with the bigint divergence. The prints
are the assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    for n in [324, 325, 400, 2**31 - 1, 2**31, 2**32]:
        print(repr(round(123.456, n)))
        print(repr(round(-123.456, n)))
        print(repr(-123.456))
        print(repr(round(1e300, n)))
        print(repr(round(1e-320, n)))
    print(repr(round(1e150, 300)))
    print(repr(round(1e300, 307)))
    print(repr(round(-3.1415, 308)))
    print(repr(-3.1415))
    print(repr(round(1e150, 309)))
    print(repr(round(1.4e-315, 315)))


probe_main()
