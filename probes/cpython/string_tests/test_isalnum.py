# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("".isalnum()))
    print(repr("a".isalnum()))
    print(repr("A".isalnum()))
    print(repr("\n".isalnum()))
    print(repr("123abc456".isalnum()))
    print(repr("a1b3c".isalnum()))
    print(repr("aBc000 ".isalnum()))
    print(repr("abc\n".isalnum()))


probe_main()
