# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("spam".removeprefix("sp")))
    print(repr("spamspamspam".removeprefix("spam")))
    print(repr("spam".removeprefix("python")))
    print(repr("spam".removeprefix("spider")))
    print(repr("spam".removeprefix("spam and eggs")))
    print(repr("".removeprefix("")))
    print(repr("".removeprefix("abcde")))
    print(repr("abcde".removeprefix("")))
    print(repr("abcde".removeprefix("abcde")))


probe_main()
