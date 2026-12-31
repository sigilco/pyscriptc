# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_float.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    for x in (round(1.23), round(1.23, None), round(1.23, ndigits=None)):
        print(repr(x))
        print(isinstance(x, int))
    else:
        pass
    for x in (round(1.78), round(1.78, None), round(1.78, ndigits=None)):
        print(repr(x))
        print(isinstance(x, int))
    else:
        pass


probe_main()
