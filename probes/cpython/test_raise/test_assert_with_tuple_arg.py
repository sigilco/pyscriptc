# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_raise.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    try:
        print(bool(False))
    except AssertionError as e:
        print(repr(str(e)))
    else:
        pass
    finally:
        pass


probe_main()
