# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_str.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    sequences = [
        (b"\x00", "\x00"),
        (b"a", "a"),
        (b"\x7f", "\x7f"),
        (b"\xc2\x80", "\x80"),
        (b"\xdf\xbf", "߿"),
        (b"\xe0\xa0\x80", "ࠀ"),
        (b"\xed\x9f\xbf", "\ud7ff"),
        (b"\xee\x80\x80", "\ue000"),
        (b"\xef\xbf\xbf", "\uffff"),
        (b"\xf0\x90\x80\x80", "𐀀"),
        (b"\xf4\x8f\xbf\xbf", "\U0010ffff"),
    ]
    for seq, res in sequences:
        print(repr(seq.decode("utf-8")))
        print(repr(res))
    else:
        pass


probe_main()
