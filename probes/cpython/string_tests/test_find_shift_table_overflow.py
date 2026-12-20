# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    N = 2**8 + 100
    pattern1 = "a" * N + "b" + "a" * N
    text1 = "babbaa" * N + pattern1
    print(repr(text1.find(pattern1)))
    pattern2 = "ddd" + "abc" * N + "eee"
    text2 = pattern2[:-1] + "ddeede" * 2 * N + pattern2 + "de" * N
    print(repr(text2.find(pattern2)))


probe_main()
