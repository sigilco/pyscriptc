# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Narrowed from CPython 3.14.9 `test_bytes.py::test_join` to the
memoryview element assertions this lane lowers. The prints are the values
under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(b".:".join([memoryview(b"ab"), b"cd"]))
    print(b".:".join([b"ab", memoryview(b"cd")]))


probe_main()
