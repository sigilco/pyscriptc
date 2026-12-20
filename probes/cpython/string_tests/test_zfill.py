# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("123".zfill(2)))
    print(repr("123".zfill(3)))
    print(repr("123".zfill(4)))
    print(repr("+123".zfill(3)))
    print(repr("+123".zfill(4)))
    print(repr("+123".zfill(5)))
    print(repr("-123".zfill(3)))
    print(repr("-123".zfill(4)))
    print(repr("-123".zfill(5)))
    print(repr("".zfill(3)))
    print(repr("34".zfill(1)))
    print(repr("34".zfill(4)))


probe_main()
