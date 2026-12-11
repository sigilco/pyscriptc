# SPDX-License-Identifier: Apache-2.0
"""An exhaustive match reads as exhaustive: a wildcard last arm whose body
always returns satisfies the return-flow scan."""

from __future__ import annotations

from tests.test_runtime_divergences import compile_and_run


def test_wildcard_match_returns(tmp_path):
    src = (
        "def classify(n: int) -> str:\n"
        "    match n:\n"
        "        case 0:\n"
        '            return "zero"\n'
        "        case _:\n"
        '            return "many"\n'
        "print(classify(0), classify(5))\n"
    )
    out, _, rc = compile_and_run(tmp_path, "match_wild", src)
    assert rc == 0 and out == b"zero many\n"


def test_capture_match_returns(tmp_path):
    src = (
        "def classify(n: int) -> str:\n"
        "    match n:\n"
        "        case 0:\n"
        '            return "zero"\n'
        "        case other:\n"
        '            return "many"\n'
        "print(classify(0), classify(5))\n"
    )
    out, _, rc = compile_and_run(tmp_path, "match_capt", src)
    assert rc == 0 and out == b"zero many\n"


def test_trailing_return_still_works(tmp_path):
    src = (
        "def fallible(n: int) -> str:\n"
        "    match n:\n"
        "        case 0:\n"
        '            return "zero"\n'
        '    return "fell"\n'
        "print(fallible(0), fallible(7))\n"
    )
    out, _, rc = compile_and_run(tmp_path, "match_trail", src)
    assert rc == 0 and out == b"zero fell\n"
