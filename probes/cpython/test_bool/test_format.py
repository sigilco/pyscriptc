# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bool.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("%d" % False))
    print(repr("%d" % True))
    print(repr("%x" % False))
    print(repr("%x" % True))


probe_main()
