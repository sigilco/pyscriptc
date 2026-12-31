# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_int.py` by
scripts/cpython_corpus_extract.py (#2326), split to the i64-sized Unicode
decimal digit cases. The oversized mixed literal remains bigint divergence
coverage rather than native-surface evidence.
"""


def probe_main() -> None:
    print(repr(int("١٢٣٤٥٦٧٨٩٠")))
    print(repr(int("١٢٣٤٥٦٧٨٩٠", 0)))


probe_main()
