# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("A".lower()))
    print(repr("A".isupper()))
    print(repr("a".upper()))
    print(repr("a".islower()))
    print(repr("A".replace("A", "a")))
    print(repr("A".isupper()))
    print(repr("a".capitalize()))
    print(repr("a".islower()))
    print(repr("a".swapcase()))
    print(repr("a".islower()))
    print(repr("a".title()))
    print(repr("a".islower()))


probe_main()
