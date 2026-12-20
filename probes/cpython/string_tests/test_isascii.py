# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `string_tests.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr("".isascii()))
    print(repr("\x00".isascii()))
    print(repr("\x7f".isascii()))
    print(repr("\x00\x7f".isascii()))
    print(repr("\x80".isascii()))
    print(repr("é".isascii()))
    for p in range(8):
        print(repr((" " * p + "\x7f").isascii()))
        print(repr((" " * p + "\x80").isascii()))
        print(repr((" " * p + "\x7f" + " " * 8).isascii()))
        print(repr((" " * p + "\x80" + " " * 8).isascii()))
    else:
        pass


probe_main()
