# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    for N in (1000, 3000, 10000, 30000):
        needle = "ab" * N
        haystack = ("ab" * (N - 1) + "b") * 2
        print(repr(haystack.find(needle)))
        print(repr(haystack.count(needle)))
        print(repr((haystack + needle).find(needle)))
        print(repr((haystack + needle).count(needle)))
    else:
        pass


probe_main()
