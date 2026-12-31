# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_format.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("%.3g" % 1505.0))
    print(repr("%#.3g" % 1505.0))
    print(repr(format(1505.0, ".3g")))
    print(repr(format(1505.0, "#.3g")))
    print(repr(format(12300050.0, ".6g")))
    print(repr(format(12300050.0, "#.6g")))


probe_main()
