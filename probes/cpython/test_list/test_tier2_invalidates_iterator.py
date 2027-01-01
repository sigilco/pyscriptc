# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_list.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    for _ in range(100):
        a: list[int] = [1, 2, 3]
        it = iter(a)
        for _ in it:
            pass
        a.append(4)
        print(repr(list(it)))


probe_main()
