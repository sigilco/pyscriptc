# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_range.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    r = range(0, 101, 2)
    print(0 in r)
    print(1 not in r)
    print(2 in r)
    print(99 not in r)
    print(100 in r)
    print(101 not in r)
    r = range(0, -20, -1)
    print(0 in r)
    print(-1 in r)
    print(-19 in r)
    print(-20 not in r)
    r = range(0, -20, -2)
    print(-18 in r)
    print(-19 not in r)
    print(-20 not in r)


probe_main()
