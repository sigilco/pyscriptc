# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("this is the rpartition method".rpartition("ti")))
    S: str = "http://www.python.org"
    print(repr(S.rpartition("://")))
    print(repr(S.rpartition("?")))
    print(repr(S.rpartition("http://")))
    print(repr(S.rpartition("org")))


probe_main()
