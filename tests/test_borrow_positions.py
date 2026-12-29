"""The fail-closed borrow-table invariant (the ownership-rot guard).

The MIR lane's escape scan reads `_RT_BORROW_POSITIONS` in miremit to know
which argument positions of a runtime composite never keep the container
past the call. The failure shape this test exists for is silent: an
admission lands in mirlower, nobody adds the borrow entry, every container
the new call touches escapes, and the whole function's teardown walk
vanishes - the leak only surfaces when somebody measures the right shape.
It bit repeatedly (str.join, ps_map_del_owning), and building this test
caught it live once more: print(container) leaked ~120 bytes per round on
master because the repr callees were never classified.

Two directions, two mechanisms:

1. Completeness (the census): every differential probe compiles to MIR,
   and every callee a probe's MIR passes a pointer-typed value to must be
   classified - a borrow-table entry, or a reasoned exemption in
   `_RT_BORROW_EXEMPT`. The probe corpus is the admission census by the
   repo's own rule (every newly lowered construct carries one), so the
   universe this scans grows exactly when the lane does. Class method
   callees and user functions are out of the scan: the interprocedural
   borrow kernel owns user functions, and class instances are not counted
   yet.
2. Anti-staleness (the static scan): every classification must name a
   callee the lane sources actually mention, so a renamed or retired
   admission cannot leave a lying entry behind.
"""

from __future__ import annotations

import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pyscriptc.miremit import _RT_BORROW_EXEMPT, _RT_BORROW_POSITIONS, _rt_borrow_positions

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "pyscriptc"
PROBES = sorted((ROOT / "probes" / "differential").glob("*.py"))

CALL_RE = re.compile(r"call @([A-Za-z0-9_.:]+)\(([^)]*)\)")
DEF_RE = re.compile(r"^\s+(v-?\d+):([a-z]+)\s*=")


# The callee families the census skips and why: user-defined functions are
# the interprocedural borrow kernel's problem (their positions are proven,
# not tabulated), class callees ride the not-yet-counted class instance
# plane, and the runtime's own memory-management internals never appear as
# value-level lane calls.
def _skip_callee(callee: str) -> bool:
    if callee.startswith("cls."):
        return True
    if callee.startswith("rt:") or "." in callee:
        return False
    # A bare callee is either a user function (skip), a lowering builtin
    # like print/strget (never a container composite), or one of the
    # lowering spellings the borrow table does carry (seq_repr, map_repr).
    return not _rt_borrow_positions(callee)


def _compile_mir(probe: Path, out_dir: Path) -> tuple[str, str | None]:
    out = out_dir / (probe.stem + ".mir")
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT / "src"), "HOME": str(Path.home())}
    try:
        subprocess.run(
            [sys.executable, "-m", "pyscriptc", "compile", str(probe), "--skip-check", "--emit", "mir", "-o", str(out)],
            cwd=ROOT,
            capture_output=True,
            timeout=180,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return probe.stem, None
    if not out.exists():
        return probe.stem, None
    return probe.stem, out.read_text(encoding="utf-8")


def _pointer_callees(text: str) -> set[str]:
    types: dict[str, str] = {}
    found: set[str] = set()
    for line in text.splitlines():
        match = DEF_RE.match(line)
        if match:
            types[match.group(1)] = match.group(2)
        for call in CALL_RE.finditer(line):
            argtypes = set()
            for arg in call.group(2).split(","):
                arg = arg.strip()
                if arg in types:
                    argtypes.add(types[arg])
            if "p" in argtypes:
                found.add(call.group(1))
    return found


@pytest.mark.linux_container
def test_every_container_receiving_callee_is_classified(tmp_path: Path) -> None:
    mirs: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=16) as pool:
        for stem, text in pool.map(lambda probe: _compile_mir(probe, tmp_path), PROBES):
            if text is not None:
                mirs[stem] = text
    # Coverage floor: a broken compile pipeline must not silently empty the
    # census - the probes overwhelmingly compile (they are the differential
    # suite's inputs), so a low count fails the test on its own.
    assert len(mirs) >= 200, f"only {len(mirs)} probes compiled to mir; the census is not representative"
    unclassified: dict[str, list[str]] = {}
    for stem, text in sorted(mirs.items()):
        for callee in sorted(_pointer_callees(text)):
            if _skip_callee(callee):
                continue
            if _rt_borrow_positions(callee) or callee in _RT_BORROW_EXEMPT:
                continue
            unclassified.setdefault(callee, []).append(stem)
    assert not unclassified, (
        "lane callees receiving containers with no borrow classification - "
        "each escapes every container it touches, silently dropping the "
        "function's teardown; add the borrow entry to _RT_BORROW_POSITIONS "
        "or the reasoned exemption to _RT_BORROW_EXEMPT in miremit.py:\n"
        + "\n".join(
            f"{callee} (probes: {', '.join(sorted(stems)[:3])})" for callee, stems in sorted(unclassified.items())
        )
    )


def test_no_stale_borrow_entries() -> None:
    """Every classification names a callee the lane sources mention."""
    corpus = ""
    for name in ("mirlower.py", "miremit.py"):
        corpus += (SRC / name).read_text(encoding="utf-8")
    stale = sorted(
        key
        for key in list(_RT_BORROW_POSITIONS) + list(_RT_BORROW_EXEMPT)
        if key.removeprefix("rt:") not in corpus and key not in corpus
    )
    assert not stale, (
        "borrow classifications for callees the lane never mentions - stale "
        "or misspelled entries mislead the ownership analysis:\n" + "\n".join(stale)
    )
