# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("".istitle()))
    print(repr("a".istitle()))
    print(repr("A".istitle()))
    print(repr("\n".istitle()))
    print(repr("A Titlecased Line".istitle()))
    print(repr("A\nTitlecased Line".istitle()))
    print(repr("A Titlecased, Line".istitle()))
    print(repr("Not a capitalized String".istitle()))
    print(repr("Not\ta Titlecase String".istitle()))
    print(repr("Not--a Titlecase String".istitle()))
    print(repr("NOT".istitle()))


probe_main()
