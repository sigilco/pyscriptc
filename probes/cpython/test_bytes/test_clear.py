# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bytes.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    b = bytearray(b"python")
    b.clear()
    print(repr(b))
    b = bytearray(b"")
    b.clear()
    print(repr(b))
    b = bytearray(b"")
    b.append(ord("r"))
    b.clear()
    b.append(ord("p"))
    print(repr(b))


probe_main()
