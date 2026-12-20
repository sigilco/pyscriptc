# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("abc".ljust(10)))
    print(repr("abc".ljust(6)))
    print(repr("abc".ljust(3)))
    print(repr("abc".ljust(2)))
    print(repr("abc".ljust(10, "*")))


probe_main()
