# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:
    print(repr("hello".startswith("he")))
    print(repr("hello".startswith("hello")))
    print(repr("hello".startswith("hello world")))
    print(repr("hello".startswith("")))
    print(repr("hello".startswith("ello")))
    print(repr("hello".startswith("ello", 1)))
    print(repr("hello".startswith("o", 4)))
    print(repr("hello".startswith("o", 5)))
    print(repr("hello".startswith("", 5)))
    print(repr("hello".startswith("lo", 6)))
    print(repr("helloworld".startswith("lowo", 3)))
    print(repr("helloworld".startswith("lowo", 3, 7)))
    print(repr("helloworld".startswith("lowo", 3, 6)))
    print(repr("".startswith("", 0, 1)))
    print(repr("".startswith("", 0, 0)))
    print(repr("".startswith("", 1, 0)))
    print(repr("hello".startswith("he", 0, -1)))
    print(repr("hello".startswith("he", -53, -1)))
    print(repr("hello".startswith("hello", 0, -1)))
    print(repr("hello".startswith("hello world", -1, -10)))
    print(repr("hello".startswith("ello", -5)))
    print(repr("hello".startswith("ello", -4)))
    print(repr("hello".startswith("o", -2)))
    print(repr("hello".startswith("o", -1)))
    print(repr("hello".startswith("", -3, -3)))
    print(repr("hello".startswith("lo", -9)))
    print(repr("hello".startswith(("he", "ha"))))
    print(repr("hello".startswith(("lo", "llo"))))
    print(repr("hello".startswith(("hellox", "hello"))))
    print(repr("hello".startswith(())))
    print(repr("helloworld".startswith(("hellowo", "rld", "lowo"), 3)))
    print(repr("helloworld".startswith(("hellowo", "ello", "rld"), 3)))
    print(repr("hello".startswith(("lo", "he"), 0, -1)))
    print(repr("hello".startswith(("he", "hel"), 0, 1)))
    print(repr("hello".startswith(("he", "hel"), 0, 2)))


probe_main()
