# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("hello".endswith("lo")))
    print(repr("hello".endswith("he")))
    print(repr("hello".endswith("")))
    print(repr("hello".endswith("hello world")))
    print(repr("helloworld".endswith("worl")))
    print(repr("helloworld".endswith("worl", 3, 9)))
    print(repr("helloworld".endswith("world", 3, 12)))
    print(repr("helloworld".endswith("lowo", 1, 7)))
    print(repr("helloworld".endswith("lowo", 2, 7)))
    print(repr("helloworld".endswith("lowo", 3, 7)))
    print(repr("helloworld".endswith("lowo", 4, 7)))
    print(repr("helloworld".endswith("lowo", 3, 8)))
    print(repr("ab".endswith("ab", 0, 1)))
    print(repr("ab".endswith("ab", 0, 0)))
    print(repr("".endswith("", 0, 1)))
    print(repr("".endswith("", 0, 0)))
    print(repr("".endswith("", 1, 0)))
    print(repr("hello".endswith("lo", -2)))
    print(repr("hello".endswith("he", -2)))
    print(repr("hello".endswith("", -3, -3)))
    print(repr("hello".endswith("hello world", -10, -2)))
    print(repr("helloworld".endswith("worl", -6)))
    print(repr("helloworld".endswith("worl", -5, -1)))
    print(repr("helloworld".endswith("worl", -5, 9)))
    print(repr("helloworld".endswith("world", -7, 12)))
    print(repr("helloworld".endswith("lowo", -99, -3)))
    print(repr("helloworld".endswith("lowo", -8, -3)))
    print(repr("helloworld".endswith("lowo", -7, -3)))
    print(repr("helloworld".endswith("lowo", 3, -4)))
    print(repr("helloworld".endswith("lowo", -8, -2)))
    print(repr("hello".endswith(("he", "ha"))))
    print(repr("hello".endswith(("lo", "llo"))))
    print(repr("hello".endswith(("hellox", "hello"))))
    print(repr("hello".endswith(())))
    print(repr("helloworld".endswith(("hellowo", "rld", "lowo"), 3)))
    print(repr("helloworld".endswith(("hellowo", "ello", "rld"), 3, -1)))
    print(repr("hello".endswith(("hell", "ell"), 0, -1)))
    print(repr("hello".endswith(("he", "hel"), 0, 1)))
    print(repr("hello".endswith(("he", "hell"), 0, 4)))


probe_main()
