# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_int.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr(int("1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1_0_1", 2)))
    print(repr(int("1_2_3_4_5_6_7_0_1_2_3", 8)))
    print(repr(int("1_2_3_4_5_6_7_8_9", 16)))
    print(repr(int("1_2_3_4_5_6_7", 32)))


probe_main()
