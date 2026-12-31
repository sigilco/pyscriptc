# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_float.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr(format(123.0, "00")))
    print(repr(format(123.34, "00f")))
    print(repr(format(123.34, "00e")))
    print(repr(format(123.34, "00g")))
    print(repr(format(123.34, "00.10f")))
    print(repr(format(123.34, "00.10e")))
    print(repr(format(123.34, "00.10g")))
    print(repr(format(123.34, "01f")))
    print(repr(format(-123.0, "00")))
    print(repr(format(-123.34, "00f")))
    print(repr(format(-123.34, "00e")))
    print(repr(format(-123.34, "00g")))
    print(repr(format(-123.34, "00.10f")))
    print(repr(format(-123.34, "00.10f")))
    print(repr(format(-123.34, "00.10e")))
    print(repr(format(-123.34, "00.10g")))


probe_main()
