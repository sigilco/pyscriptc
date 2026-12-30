# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_exception_variations.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    hit_finally: bool = False
    hit_inner_except: bool = False
    hit_inner_finally: bool = False
    try:
        try:
            raise Exception("inner exception")
        except:
            hit_inner_except: bool = True
        finally:
            hit_inner_finally: bool = True
    finally:
        hit_finally: bool = True
    print(bool(hit_inner_except))
    print(bool(hit_inner_finally))
    print(bool(hit_finally))


probe_main()
