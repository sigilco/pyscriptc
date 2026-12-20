# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_str.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr(repr("𐀀")))
    print(repr("'%c'" % (65536,)))
    print(repr(repr("\U00100001")))


probe_main()
