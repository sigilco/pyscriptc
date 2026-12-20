# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_pow.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print(repr(pow(3, 3) % 8))
    print(repr(pow(3, 3, 8)))
    print(repr(pow(3, 3) % -8))
    print(repr(pow(3, 3, -8)))
    print(repr(pow(3, 2) % -2))
    print(repr(pow(3, 2, -2)))
    print(repr(pow(-3, 3) % 8))
    print(repr(pow(-3, 3, 8)))
    print(repr(pow(-3, 3) % -8))
    print(repr(pow(-3, 3, -8)))
    print(repr(pow(5, 2) % -8))
    print(repr(pow(5, 2, -8)))
    print(repr(pow(3, 3) % 8))
    print(repr(pow(3, 3, 8)))
    print(repr(pow(3, 3) % -8))
    print(repr(pow(3, 3, -8)))
    print(repr(pow(3, 2) % -2))
    print(repr(pow(3, 2, -2)))
    print(repr(pow(-3, 3) % 8))
    print(repr(pow(-3, 3, 8)))
    print(repr(pow(-3, 3) % -8))
    print(repr(pow(-3, 3, -8)))
    print(repr(pow(5, 2) % -8))
    print(repr(pow(5, 2, -8)))
    for i in range(-10, 11):
        for j in range(0, 6):
            for k in range(-7, 11):
                if j >= 0 and k != 0:
                    print(repr(pow(i, j) % k))
                    print(repr(pow(i, j, k)))
                else:
                    pass
                if j >= 0 and k != 0:
                    print(repr(pow(int(i), j) % k))
                    print(repr(pow(int(i), j, k)))
                else:
                    pass
            else:
                pass
        else:
            pass
    else:
        pass


probe_main()
