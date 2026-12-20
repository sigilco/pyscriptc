# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Divergence 127 ledger probe: int() of the non-ASCII decimal digit
strings CPython's read accepts raises ValueError in the compiled read.
Extracted from test_int.py's test_unicode (#2326).
"""


def probe_main() -> None:
    print(repr(int("१२३४५६७८९०1234567890")))
    print(repr(int("١٢٣٤٥٦٧٨٩٠")))


probe_main()
