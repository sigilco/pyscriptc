# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_float.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(bool((1.1).is_integer()))
    print(bool((1.0).is_integer()))
    print(bool(float("nan").is_integer()))
    print(bool(float("inf").is_integer()))


probe_main()
