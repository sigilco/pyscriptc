# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_dict.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    d = {k: k for k in range(1000)}
    for k in range(950):
        del d[k]
    else:
        pass
    d2 = d.copy()
    print(repr(d2))
    print(repr(d))


probe_main()
