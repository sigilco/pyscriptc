# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Narrowed from CPython 3.14.9 `test_bytes.py::test_hex_separator_six_bytes`
to the positional str/bytes separator spellings this lane lowers. Keyword
spellings stay fenced. The prints are the values under test; CPython is the
oracle.
"""


def probe_main() -> None:
    six_bytes = bytes(range(3, 18, 3))
    print(six_bytes.hex())
    print(six_bytes.hex(".", 1))
    print(six_bytes.hex(" ", 2))
    print(six_bytes.hex("-", 3))
    print(six_bytes.hex(":", 4))
    print(six_bytes.hex(":", 5))
    print(six_bytes.hex(":", 6))
    print(six_bytes.hex(":", 95))
    print(six_bytes.hex("_", -3))
    print(six_bytes.hex(":", -4))
    print(six_bytes.hex(b"@", -5))
    print(six_bytes.hex(":", -6))
    print(six_bytes.hex(" ", -95))


probe_main()
