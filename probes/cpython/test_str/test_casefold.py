# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_str.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("hello".casefold()))
    print(repr("hELlo".casefold()))
    print(repr("ß".casefold()))
    print(repr("ﬁ".casefold()))
    print(repr("Σ".casefold()))
    print(repr("AͅΣ".casefold()))
    print(repr("µ".casefold()))


probe_main()
