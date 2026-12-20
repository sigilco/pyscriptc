# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("".isalpha()))
    print(repr("a".isalpha()))
    print(repr("A".isalpha()))
    print(repr("\n".isalpha()))
    print(repr("abc".isalpha()))
    print(repr("aBc123".isalpha()))
    print(repr("abc\n".isalpha()))


probe_main()
