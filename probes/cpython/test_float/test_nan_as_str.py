# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_float.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr(repr(1e300 * 1e300 * 0)))
    print(repr(repr(-1e300 * 1e300 * 0)))
    print(repr(str(1e300 * 1e300 * 0)))
    print(repr(str(-1e300 * 1e300 * 0)))


probe_main()
