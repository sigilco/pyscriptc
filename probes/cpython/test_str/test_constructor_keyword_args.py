# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_str.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr(str(object="foo")))
    print(repr(str(object=b"foo", encoding="utf-8")))
    print(repr(str(b"foo", errors="strict")))
    print(repr(str(object=b"foo", errors="strict")))


probe_main()
