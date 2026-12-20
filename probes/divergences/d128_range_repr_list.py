# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Divergence 128 ledger probe: repr of a range value spells the list
representation in a program whose range uses stay sequence-shaped.
Extracted from test_range.py's test_repr (#2326).
"""


def probe_main() -> None:
    print(repr(range(1)))
    print(repr(range(1, 2)))
    print(repr(range(1, 2, 3)))


probe_main()
