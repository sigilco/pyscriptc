# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("   hello   ".strip()))
    print(repr("   hello   ".lstrip()))
    print(repr("   hello   ".rstrip()))
    print(repr("hello".strip()))
    b: str = " \t\n\r\x0c\x0babc \t\n\r\x0c\x0b"
    print(repr(b.strip()))
    print(repr(b.lstrip()))
    print(repr(b.rstrip()))
    print(repr("   hello   ".strip(None)))
    print(repr("   hello   ".lstrip(None)))
    print(repr("   hello   ".rstrip(None)))
    print(repr("hello".strip(None)))


probe_main()
