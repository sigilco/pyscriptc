"""The PS1104 probe (benchmarks/ps1104_probe.py) measures, and stays honest.

The projection the selfnative report made (clearing PS1104 moves native
definitions 23% to 59%) is pinned here so the probe's classification
logic cannot drift silently: the fence-shape table, the blocked-only
counting, and the remaining must-fence gate all have a receipt. Since the
bare-Any erasure (#1820) the bare shape compiles, so the gate probes the
rest of the dynamic family through TypeVar and the blocked-only pool in
the compiler tree is empty — the pins now prove the erasure holds.
Measurement only, no lowering changes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "benchmarks" / "ps1104_probe.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(PROBE), *args], cwd=ROOT, capture_output=True, text=True, timeout=900)


def test_ps1104_probe_classifies_the_shapes(tmp_path: Path) -> None:
    """The shape table splits dict[..., Any] from bare Any and object."""

    from benchmarks.ps1104_probe import classify

    assert classify("def f(d: dict[str, Any]) -> int: ...") == "dict[..., Any]"
    assert classify("def f(xs: list[Any]) -> int: ...") == "list[..., Any]"
    assert classify("def f(x: Any) -> int: ...") == "bare Any"
    assert classify("def f(x: object) -> int: ...") == "object"
    assert classify("def f(x: int) -> int: ...") == "other"


def test_ps1104_probe_on_a_small_file_counts_the_only_fences(tmp_path: Path) -> None:
    """A file whose definitions fence only on PS1104 reports them as such.

    The case probes through bare `TypeVar`: bare `Any` erased to the
    tagged dynamic value in #1820, so the dynamic family's remaining
    members carry the fence.
    """

    case = tmp_path / "case.py"
    case.write_text(
        "from typing import TypeVar\n\n\ndef count(fence: TypeVar) -> int:\n    return len(fence)\n",
        encoding="utf-8",
    )
    got = _run(str(case), "--json")
    assert got.returncode == 0, got.stderr
    result = json.loads(got.stdout)
    assert result["ps1104Fences"] == 1
    assert result["byShape"] == {"other": 1}
    assert result["definitionsBlockedOnlyByPS1104"] == 1
    # The definition moves into the projected pool: native + 1.
    assert result["projectedNativeIfCleared"] == result["native"] + 1


def test_ps1104_probe_a_definition_with_a_second_root_stays_out(tmp_path: Path) -> None:
    """The erasure retired the blocked-only pool in the compiler tree.

    Before #1820 the probe measured 329 of 339 self-host definitions
    blocked only by PS1104 — nearly all of them on bare `Any`. With the
    bare shape erased the pool is empty: no definition in the compiler
    tree fences PS1104 at all, alone or beside a second root. The pin is
    the proof the erasure holds — a regression that re-fences bare `Any`
    moves both counts off zero.
    """

    from pyscriptc.coverage import build_report

    report = build_report(ROOT / "src" / "pyscriptc")
    fences = report.get("fences", [])
    by_index = {i: f for i, f in enumerate(fences)}
    double = 0
    only = 0
    for definition in report.get("definitions", []):
        codes = {by_index[i]["code"] for i in definition.get("fences", []) if i in by_index}
        if "PS1104" in codes:
            if codes <= {"PS1104"}:
                only += 1
            else:
                double += 1
    assert only == 0, only
    assert double == 0, double


def test_dynamic_family_still_fences_ps1104(tmp_path: Path) -> None:
    """The must-fence gate, post-erasure: bare `Any` compiles clean (the
    #1820 erasure) while the rest of the dynamic family keeps PS1104."""

    from pyscriptc.coverage import build_report

    bare = tmp_path / "bare.py"
    bare.write_text(
        "from typing import Any\n\n\ndef f(x: Any) -> int:\n    return 1\n",
        encoding="utf-8",
    )
    report = build_report(bare)
    assert all(fence["code"] != "PS1104" for fence in report.get("fences", []))

    case = tmp_path / "typevar.py"
    case.write_text(
        "from typing import TypeVar\n\n\ndef f(x: TypeVar) -> int:\n    return 1\n",
        encoding="utf-8",
    )
    report = build_report(case)
    codes = {fence["code"] for fence in report.get("fences", [])}
    assert "PS1104" in codes
