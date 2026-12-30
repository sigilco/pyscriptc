# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bool.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(isinstance(True, bool) is True)
    print(isinstance(False, bool) is True)
    print(isinstance(True, int) is True)
    print(isinstance(False, int) is True)
    print(isinstance(1, bool) is False)
    print(isinstance(0, bool) is False)


probe_main()
