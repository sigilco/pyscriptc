# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bytes.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr(b"abc" == bytes(b"abc")))
    print(repr(b"ab" != bytes(b"abc")))
    print(repr(b"ab" <= bytes(b"abc")))
    print(repr(b"ab" < bytes(b"abc")))
    print(repr(b"abc" >= bytes(b"ab")))
    print(repr(b"abc" > bytes(b"ab")))
    print(repr(b"abc" != bytes(b"abc")))
    print(repr(b"ab" == bytes(b"abc")))
    print(repr(b"ab" > bytes(b"abc")))
    print(repr(b"ab" >= bytes(b"abc")))
    print(repr(b"abc" < bytes(b"ab")))
    print(repr(b"abc" <= bytes(b"ab")))
    print(repr(bytes(b"abc") == b"abc"))
    print(repr(bytes(b"ab") != b"abc"))
    print(repr(bytes(b"ab") <= b"abc"))
    print(repr(bytes(b"ab") < b"abc"))
    print(repr(bytes(b"abc") >= b"ab"))
    print(repr(bytes(b"abc") > b"ab"))
    print(repr(bytes(b"abc") != b"abc"))
    print(repr(bytes(b"ab") == b"abc"))
    print(repr(bytes(b"ab") > b"abc"))
    print(repr(bytes(b"ab") >= b"abc"))
    print(repr(bytes(b"abc") < b"ab"))
    print(repr(bytes(b"abc") <= b"ab"))


probe_main()
