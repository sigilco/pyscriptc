# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("abc".__getitem__(slice(0, 1000))))
    print(repr("abc".__getitem__(slice(0, 3))))
    print(repr("abc".__getitem__(slice(0, 2))))
    print(repr("abc".__getitem__(slice(1, 3))))
    print(repr("abc".__getitem__(slice(1, 2))))
    print(repr("abc".__getitem__(slice(2, 2))))
    print(repr("abc".__getitem__(slice(1000, 1000))))
    print(repr("abc".__getitem__(slice(2000, 1000))))
    print(repr("abc".__getitem__(slice(2, 1))))


probe_main()
