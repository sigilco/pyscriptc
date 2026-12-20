# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("".isspace()))
    print(repr("a".isspace()))
    print(repr(" ".isspace()))
    print(repr("\t".isspace()))
    print(repr("\r".isspace()))
    print(repr("\n".isspace()))
    print(repr(" \t\r\n".isspace()))
    print(repr(" \t\r\na".isspace()))


probe_main()
