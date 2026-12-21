# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_int.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    try:
        int("+")
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    try:
        int("-")
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    try:
        int("- 1")
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    try:
        int("+ 1")
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    try:
        int(" + 1 ")
        print("raise-miss")
    except ValueError:
        print("raise-hit")


probe_main()
