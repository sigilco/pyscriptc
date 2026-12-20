# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("xyzzyhelloxyzzy".strip("xyz")))
    print(repr("xyzzyhelloxyzzy".lstrip("xyz")))
    print(repr("xyzzyhelloxyzzy".rstrip("xyz")))
    print(repr("hello".strip("xyz")))
    print(repr("mississippi".strip("mississippi")))
    print(repr("mississippi".strip("i")))


probe_main()
