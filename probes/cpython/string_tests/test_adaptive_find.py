# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    for N in (1000, 10000, 100000, 1000000):
        A, B = ("a" * N, "b" * N)
        haystack = A + A + B + A + A
        needle = A + B + B + A
        print(repr(haystack.find(needle)))
        print(repr(haystack.count(needle)))
        print(repr((haystack + needle).find(needle)))
        print(repr((haystack + needle).count(needle)))
    else:
        pass


probe_main()
