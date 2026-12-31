# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_int.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    try:
        int("0", 5.5)
        print("raise-miss")
    except TypeError:
        print("raise-hit")
    try:
        int("0", 5.0)
        print("raise-miss")
    except TypeError:
        print("raise-hit")


probe_main()
