# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_exception_variations.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    hit_except: bool = False
    hit_else: bool = False
    try:
        raise Exception("foo!")
    except:
        hit_except: bool = True
    else:
        hit_else: bool = True
    finally:
        pass
    print(bool(hit_else))
    print(bool(hit_except))


probe_main()
