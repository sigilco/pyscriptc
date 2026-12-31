# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    s: str = "hello"
    print(repr(s.find("l", None)))
    print(repr(s.find("l", -2, None)))
    print(repr(s.find("l", None, -2)))
    print(repr(s.find("h", None, None)))
    print(repr(s.rfind("l", None)))
    print(repr(s.rfind("l", -2, None)))
    print(repr(s.rfind("l", None, -2)))
    print(repr(s.rfind("h", None, None)))
    print(repr(s.index("l", None)))
    print(repr(s.index("l", -2, None)))
    print(repr(s.index("l", None, -2)))
    print(repr(s.index("h", None, None)))
    print(repr(s.rindex("l", None)))
    print(repr(s.rindex("l", -2, None)))
    print(repr(s.rindex("l", None, -2)))
    print(repr(s.rindex("h", None, None)))
    print(repr(s.count("l", None)))
    print(repr(s.count("l", -2, None)))
    print(repr(s.count("l", None, -2)))
    print(repr(s.count("x", None, None)))
    print(repr(s.endswith("o", None)))
    print(repr(s.endswith("lo", -2, None)))
    print(repr(s.endswith("l", None, -2)))
    print(repr(s.endswith("x", None, None)))
    print(repr(s.startswith("h", None)))
    print(repr(s.startswith("l", -2, None)))
    print(repr(s.startswith("h", None, -2)))
    print(repr(s.startswith("x", None, None)))


probe_main()
