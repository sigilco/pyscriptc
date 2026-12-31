# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Narrowed from CPython 3.14.9 `test_bytes.py::test_hex_separator_basics`
to the keyword separator spellings this lane lowers. The bytes and
bytearray rows mirror the test class's `type2test` parameterization. The
prints are the values under test; CPython is the oracle.
"""


def probe_main() -> None:
    three_bytes = b"\xb9\x01\xef"
    print(three_bytes.hex(sep=":", bytes_per_sep=2))
    print(three_bytes.hex(sep="*", bytes_per_sep=-2))
    three_bytearray = bytearray(b"\xb9\x01\xef")
    print(three_bytearray.hex(sep=":", bytes_per_sep=2))
    print(three_bytearray.hex(sep="*", bytes_per_sep=-2))


probe_main()
