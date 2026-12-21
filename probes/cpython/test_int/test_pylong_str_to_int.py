# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_int.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    v1 = 1 << 100000
    s = str(v1)
    v2 = int(s)
    print(bool(v1 == v2))
    v3 = int(" -" + s)
    print(bool(-v1 == v3))
    v4 = int(" +" + s + " ")
    print(bool(v1 == v4))
    try:
        int(s + "z")
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    try:
        int(s + "_")
        print("raise-miss")
    except ValueError:
        print("raise-hit")
    try:
        int("_" + s)
        print("raise-miss")
    except ValueError:
        print("raise-hit")


probe_main()
