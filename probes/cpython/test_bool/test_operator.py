# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bool.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    import operator

    print(operator.truth(0) is False)
    print(operator.truth(1) is True)
    print(operator.not_(1) is False)
    print(operator.not_(0) is True)
    print(operator.contains([], 1) is False)
    print(operator.contains([1], 1) is True)
    print(operator.lt(0, 0) is False)
    print(operator.lt(0, 1) is True)
    print(operator.is_(True, True) is True)
    print(operator.is_(True, False) is False)
    print(operator.is_not(True, True) is False)
    print(operator.is_not(True, False) is True)


probe_main()
