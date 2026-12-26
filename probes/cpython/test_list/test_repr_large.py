# Derived from the CPython 3.14.9 test suite (PSF-2.0).
"""Extracted from CPython 3.14.9 `test_list.py` by
scripts/cpython_corpus_extract.py (#2326). The prints are the
assertion values under test; CPython is the oracle. Simple
annotations are compile scaffolding inferred by extraction.
"""


def probe_main() -> None:

    def check(n: int) -> None:
        l: list[int] = [0] * n
        s: str = repr(l)
        print(repr(s))
        print(repr("[" + ", ".join(["0"] * n) + "]"))

    check(10)
    check(1000000)


probe_main()
