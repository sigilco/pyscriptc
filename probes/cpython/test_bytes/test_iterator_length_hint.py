# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bytes.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    ba = bytearray(b"ab")
    it = iter(ba)
    next(it)
    ba.clear()
    print(repr(list(it)))


probe_main()
