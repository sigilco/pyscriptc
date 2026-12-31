# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("".__contains__("")))
    print(repr("abc".__contains__("")))
    print(repr("abc".__contains__("\x00")))
    print(repr("\x00abc".__contains__("\x00")))
    print(repr("abc\x00".__contains__("\x00")))
    print(repr("\x00abc".__contains__("a")))
    print(repr("asdf".__contains__("asdf")))
    print(repr("asd".__contains__("asdf")))
    print(repr("".__contains__("asdf")))


probe_main()
