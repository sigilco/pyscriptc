# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_range.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    r = range(0)
    print(0 not in r)
    print(1 not in r)
    r = range(0, -10)
    print(0 not in r)
    print(-1 not in r)
    print(1 not in r)


probe_main()
