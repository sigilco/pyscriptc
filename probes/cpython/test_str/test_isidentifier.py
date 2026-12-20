# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_str.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(bool("a".isidentifier()))
    print(bool("Z".isidentifier()))
    print(bool("_".isidentifier()))
    print(bool("b0".isidentifier()))
    print(bool("bc".isidentifier()))
    print(bool("b_".isidentifier()))
    print(bool("µ".isidentifier()))
    print(bool("𝔘𝔫𝔦𝔠𝔬𝔡𝔢".isidentifier()))
    print(bool(" ".isidentifier()))
    print(bool("[".isidentifier()))
    print(bool("©".isidentifier()))
    print(bool("0".isidentifier()))


probe_main()
