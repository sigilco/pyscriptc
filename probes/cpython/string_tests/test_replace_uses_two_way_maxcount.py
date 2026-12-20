# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    A, B = ("A" * 1000, "B" * 1000)
    AABAA = A + A + B + A + A
    ABBA = A + B + B + A
    print(repr((AABAA + ABBA).replace(ABBA, "ccc", 0)))
    print(repr((AABAA + ABBA).replace(ABBA, "ccc", 1)))
    print(repr((AABAA + ABBA).replace(ABBA, "ccc", 2)))


probe_main()
