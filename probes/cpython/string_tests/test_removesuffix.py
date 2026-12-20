# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("spam".removesuffix("am")))
    print(repr("spamspamspam".removesuffix("spam")))
    print(repr("spam".removesuffix("python")))
    print(repr("spam".removesuffix("blam")))
    print(repr("spam".removesuffix("eggs and spam")))
    print(repr("".removesuffix("")))
    print(repr("".removesuffix("abcde")))
    print(repr("abcde".removesuffix("")))
    print(repr("abcde".removesuffix("abcde")))


probe_main()
