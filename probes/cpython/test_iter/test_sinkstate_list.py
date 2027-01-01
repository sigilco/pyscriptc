# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_iter.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    a = list(range(5))
    b = iter(a)
    print(repr(list(b)))
    print(repr(list(range(5))))
    a.extend(range(5, 10))
    print(repr(list(b)))


probe_main()
