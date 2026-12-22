"""The verdict battery: one test per verdict shape of the bounded verifier.

Every probe replicates evidence from the spike validation; the suite is
the regression net for the mir-to-z3 encoding, the checked-arithmetic
contract, the division lane, contracts, and the container slices.
"""

import pytest

pytest.importorskip("z3")

from pyscriptc.verifytool import verify_file


def verdicts_for(tmp_path, source: str, name: str = "probe.py"):
    path = tmp_path / name
    path.write_text(source)
    return {v.function: v for v in verify_file(str(path))}


def test_i64min_overflow_crash_found(tmp_path):
    src = (
        "def abs_val(x: int) -> int:\n"
        "    if x < 0:\n        r = 0 - x\n"
        "    else:\n        r = x\n"
        "    assert r >= 0\n    return r\n"
    )
    verdict = verdicts_for(tmp_path, src)["abs_val"]
    assert verdict.status == "counterexample"
    assert "OverflowError" in verdict.detail
    assert verdict.inputs.get("arg0") == -(1 << 63)


def test_verified_clean_branching(tmp_path):
    src = (
        "def max2(a: int, b: int) -> int:\n"
        "    if a > b:\n        m = a\n"
        "    else:\n        m = b\n"
        "    assert m >= a\n    assert m >= b\n    return m\n"
    )
    assert verdicts_for(tmp_path, src)["max2"].status == "verified"


def test_requires_precondition_load_bearing(tmp_path):
    src = (
        "def clamp(x: int, lo: int, hi: int) -> int:\n"
        "    requires(lo <= hi)\n"
        "    if x < lo:\n        r = lo\n"
        "    elif x > hi:\n        r = hi\n"
        "    else:\n        r = x\n"
        "    assert r >= lo\n    assert r <= hi\n    return r\n"
    )
    assert verdicts_for(tmp_path, src)["clamp"].status == "verified"


def test_wrong_spec_false_identity_disproven(tmp_path):
    # x//2 + x%2 == x is NOT the division identity; the correct one is
    # (x//2)*2 + x%2 == x. The counterexample is the spec-correlation
    # defense working against a wrong agent-authored contract.
    src = "def halvesum(x: int) -> int:\n    r = x // 2 + x % 2\n    assert r == x\n    return r\n"
    assert verdicts_for(tmp_path, src)["halvesum"].status == "counterexample"


def test_floor_division_verified(tmp_path):
    src = (
        "def halve(x: int) -> int:\n"
        "    requires(x >= 0)\n"
        "    r = x // 2\n"
        "    assert r <= x\n    assert r >= 0\n    return r\n"
    )
    assert verdicts_for(tmp_path, src)["halve"].status == "verified"


def test_unbounded_loop_reports_incomplete_honestly(tmp_path):
    src = (
        "def sum_to(n: int) -> int:\n"
        "    total = 0\n    i = 0\n"
        "    while i < n:\n        total = total + i\n        i = i + 1\n"
        "    assert total >= 0\n    return total\n"
    )
    assert verdicts_for(tmp_path, src)["sum_to"].status == "incomplete"


def test_list_aliasing_mutation_visible(tmp_path):
    src = (
        "def aliased(xs: list[int]) -> int:\n"
        "    ys: list[int] = xs\n"
        "    ys.append(1)\n"
        "    n: int = len(xs)\n"
        "    assert n >= 1\n    return n\n"
    )
    assert verdicts_for(tmp_path, src)["aliased"].status == "verified"


def test_list_unguarded_index_is_keyerror_lane(tmp_path):
    src = "def badindex(xs: list[int], i: int) -> int:\n    v: int = xs[i]\n    assert v >= 0 or v < 0\n    return v\n"
    verdict = verdicts_for(tmp_path, src)["badindex"]
    assert verdict.status == "counterexample"
    assert "IndexError" in verdict.detail


def test_list_construction_push_readback(tmp_path):
    src = (
        "def buildit(n: int) -> int:\n"
        "    xs: list[int] = [1, 2]\n"
        "    xs.append(n)\n"
        "    v: int = xs[2]\n"
        "    assert v == n\n    return v\n"
    )
    assert verdicts_for(tmp_path, src)["buildit"].status == "verified"


def test_dict_insert_length_semantics(tmp_path):
    src = (
        "def count_keys(d: dict[int, int], k: int) -> int:\n"
        "    before: int = len(d)\n"
        "    if k in d:\n"
        "        d[k] = 99\n"
        "        after: int = len(d)\n"
        "        assert after == before\n"
        "    else:\n"
        "        d[k] = 99\n"
        "        after2: int = len(d)\n"
        "        assert after2 == before + 1\n"
        "    return len(d)\n"
    )
    assert verdicts_for(tmp_path, src)["count_keys"].status == "verified"


def test_dict_unguarded_read_keyerror(tmp_path):
    src = "def unguarded(d: dict[int, int], k: int) -> int:\n    v: int = d[k]\n    return v\n"
    verdict = verdicts_for(tmp_path, src)["unguarded"]
    assert verdict.status == "counterexample"
    assert "KeyError" in verdict.detail


def test_loop_over_container_verified(tmp_path):
    src = (
        "def findfirst(xs: list[int], target: int) -> int:\n"
        "    requires(len(xs) <= 3)\n"
        "    i: int = 0\n"
        "    while i < len(xs):\n"
        "        if xs[i] == target:\n            return i\n"
        "        i = i + 1\n"
        "    return -1\n"
    )
    assert verdicts_for(tmp_path, src)["findfirst"].status == "verified"


def test_ensures_closes_verify_and_fix_loop(tmp_path):
    src = (
        "def absdone(x: int) -> int:\n"
        "    requires(x > -9223372036854775808)\n"
        "    if x < 0:\n        r = 0 - x\n"
        "    else:\n        r = x\n"
        "    ensures(r >= 0)\n"
        "    return r\n"
    )
    assert verdicts_for(tmp_path, src)["absdone"].status == "verified"


def test_out_of_lane_is_loud_refusal(tmp_path):
    src = "def noisy(x: int) -> int:\n    s = str(x)\n    return len(s)\n"
    verdict = verdicts_for(tmp_path, src)["noisy"]
    assert verdict.status == "unsupported"
