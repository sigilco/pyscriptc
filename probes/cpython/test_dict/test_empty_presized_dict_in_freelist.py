# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_dict.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    try:
        d = {"a": 1 // 0, "b": None, "c": None, "d": None, "e": None, "f": None, "g": None, "h": None}
        print("raise-miss")
    except ZeroDivisionError:
        print("raise-hit")
    d = {}


probe_main()
