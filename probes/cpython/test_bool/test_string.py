# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_bool.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle.
"""


def probe_main() -> None:
    print("xyz".endswith("z") is True)
    print("xyz".endswith("x") is False)
    print("xyz0123".isalnum() is True)
    print("@#$%".isalnum() is False)
    print("xyz".isalpha() is True)
    print("@#$%".isalpha() is False)
    print("0123".isdigit() is True)
    print("xyz".isdigit() is False)
    print("xyz".islower() is True)
    print("XYZ".islower() is False)
    print("0123".isdecimal() is True)
    print("xyz".isdecimal() is False)
    print("0123".isnumeric() is True)
    print("xyz".isnumeric() is False)
    print(" ".isspace() is True)
    print("\xa0".isspace() is True)
    print("\u3000".isspace() is True)
    print("XYZ".isspace() is False)
    print("X".istitle() is True)
    print("x".istitle() is False)
    print("XYZ".isupper() is True)
    print("xyz".isupper() is False)
    print("xyz".startswith("x") is True)
    print("xyz".startswith("z") is False)


probe_main()
