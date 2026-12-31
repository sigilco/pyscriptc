# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bytes.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    b = bytearray()
    alloc = b.__alloc__()
    print(alloc >= 0)
    seq = [alloc]
    for _i in range(100):
        b += b"x"
        alloc = b.__alloc__()
        print(alloc > len(b))
        if alloc not in seq:
            seq.append(alloc)


probe_main()
