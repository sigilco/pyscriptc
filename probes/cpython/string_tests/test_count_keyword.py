# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("aa".replace("a", "b", 0)))
    print(repr("aa".replace("a", "b", count=0)))
    print(repr("aa".replace("a", "b", 1)))
    print(repr("aa".replace("a", "b", count=1)))
    print(repr("aa".replace("a", "b", 2)))
    print(repr("aa".replace("a", "b", count=2)))
    print(repr("aa".replace("a", "b", 3)))
    print(repr("aa".replace("a", "b", count=3)))


probe_main()
