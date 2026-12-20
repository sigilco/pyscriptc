# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("abc".center(10)))
    print(repr("abc".center(6)))
    print(repr("abc".center(3)))
    print(repr("abc".center(2)))
    print(repr("abc".center(10, "*")))


probe_main()
