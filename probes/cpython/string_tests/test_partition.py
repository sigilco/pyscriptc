# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("this is the partition method".partition("ti")))
    S: str = "http://www.python.org"
    print(repr(S.partition("://")))
    print(repr(S.partition("?")))
    print(repr(S.partition("http://")))
    print(repr(S.partition("org")))


probe_main()
