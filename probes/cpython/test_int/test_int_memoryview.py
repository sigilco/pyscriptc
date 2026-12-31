# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_int.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr(int(memoryview(b"123")[1:3])))
    print(repr(int(memoryview(b"123\x00")[1:3])))
    print(repr(int(memoryview(b"123 ")[1:3])))
    print(repr(int(memoryview(b"123A")[1:3])))
    print(repr(int(memoryview(b"1234")[1:3])))


probe_main()
