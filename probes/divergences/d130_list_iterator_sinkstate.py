# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Divergence 130 ledger probe: a list iterator the program drained to
the end stays dead in CPython (the exhaustion drops the iterator's
reference to the list), where the compiled iteration keeps indexing the
list and revives when the list grows. Extracted from test_iter.py's
test_sinkstate_list (#2326).
"""


def probe_main() -> None:
    a = list(range(5))
    b = iter(a)
    print(repr(list(b)))
    a.extend(range(5, 10))
    print(repr(list(b)))


probe_main()
