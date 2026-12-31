# ruff: noqa: B905 - zip(strict=) is outside the lowered zip surface under test.
# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_iter.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    a = range(5)
    e = enumerate(a)
    b = iter(e)
    print(repr(list(b)))
    print(repr(list(zip(range(5), range(5)))))
    print(repr(list(b)))


probe_main()
