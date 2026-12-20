# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("".isupper()))
    print(repr("a".isupper()))
    print(repr("A".isupper()))
    print(repr("\n".isupper()))
    print(repr("ABC".isupper()))
    print(repr("AbC".isupper()))
    print(repr("ABC\n".isupper()))


probe_main()
