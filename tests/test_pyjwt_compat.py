"""PyJWT 2.15.1 HMAC surface: the vendored files stay fenced, the compat port round-trips.

Two halves:

- ``benchmarks/compat/pyjwt/src/jwt`` is the minimal import closure of
  ``jwt.encode``/``jwt.decode`` for HS256, byte-identical to the top100 pin.
  Its compile still fences; the test pins today's fence count so progress
  toward compiling real PyJWT unchanged is measurable.
- ``benchmarks/compat/pyjwt/src/jwtapp`` compiles ``jwt_compat.py``, the
  HMAC-only adaptation, and runs an encode/decode round-trip. The produced
  token must equal the one real PyJWT emits for the same payload, so the test
  generates the expectation with the vendored package under CPython.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import run_cli

ROOT = Path(__file__).resolve().parents[1]
TOP100 = ROOT / "benchmarks" / "compat" / "top100" / "src"
FIXTURE = ROOT / "benchmarks" / "compat" / "pyjwt" / "src"


def test_real_pyjwt_hmac_tree_still_fences() -> None:
    """The byte-identical import closure does not compile today.

    Pin the fence count, not the code list: shrinking or reshaping it is the
    signal that backlog items are landing. Update the number when a lowering
    clears fences here; the README's family table explains what remains.
    """

    proc = run_cli("compile", str(FIXTURE / "jwt"), "--emit", "ir", "-o", os.devnull, "--skip-check")
    assert proc.returncode == 3
    # 105 fences after T2-2 (`abc` import, `ABC` base, and `@abstractmethod`
    # erase, -2 from the 107 left by T2-3 kw-only normalization).
    # 100 fences after the E2 M2 builtin exception hierarchy: `jwt/warnings.py`
    # defines warning classes on `DeprecationWarning` and `UserWarning`, which
    # the hierarchy table now lowers, so five export fences cleared (105 - 5).
    # 96 after the generator work (#165): the `collections.abc` import and
    # the Iterator/Sequence annotations lower, so four fences clear; one
    # SigOptions annotation fence reshapes.
    # 95 after the str model S1 (#473): the AnnAssign fence branch binds the
    # name on a fenced annotation, clearing the `byte_length` PS1001
    # follow-on fence in jwt/utils.py.
    # 93 after the local, parameter and return inference (#500): the vendored
    # tree's own unannotated locals and defaulted parameters now bind from
    # their values, clearing two fences in jwt/math_.py.
    # 80 after the PEP 585 self-host fix (#855) and the typed-HIR fence work: the
    # vendored tree lowers ten more annotations.
    # 79 after class-body constants (#732): one class attribute fence clears.
    # 73 after the uuid/binascii/shlex/secrets stdlib subsets: two import
    # fences in the vendored tree clear.
    # 72 after class-body runtime values (#732): the `Algorithm` base class's
    # `prepare_key`/`algorithm` method table assignment no longer fences.
    # 66 after the erased unions, forward references and type aliases (#413):
    # the vendored tree's multi-arm union annotations lower now.
    # 65 after the library-receipt slices (#415): the assigned-type narrowing
    # (`if x is None: x = v`) clears one more fence in the vendored tree.
    # 63 after the scalar numeric methods: int.bit_count and int.bit_length
    # lower, clearing the two remaining vendored-tree bit-op fences.
    # 62 after the if-test evaluation-order reorder (the walrus slice): the
    # test expression now lowers before either branch body, so one fence
    # cascade in the vendored tree no longer double-counts a body fence that
    # only the test's failure used to trigger.
    # 60 after the bare-Any erasure (#1820): the vendored tree's two bare
    # `Any` annotation fences erase onto the tagged dynamic value.
    # 61 after the binding-site fence (#1866): `_PEM_MARKER_RE` joins its
    # pattern at runtime, so no binding path can carry it and the compile
    # already failed on the use-site symptoms; the count grows by the one
    # honest root the cascade was missing.
    # 62 after the cascade matching went file-scoped (#1866 piece b): one
    # vendored-tree fence used to attach to a same-named root in another
    # file, which is a different name resolution entirely; it now correctly
    # stands as its own root.
    # 59 after int.from_bytes (#2048): the vendored tree's byteorder= decode
    # calls in utils.py/algorithms.py lower, clearing one construct fence.
    # 57 after the closed scalar/class unions: two union annotations in the
    # vendored tree now lower instead of cascading into import fences.
    # Shrinking means a backlog lowering cleared fences here; update the pin
    # when that happens. `compile` prints at most 3 root fences and counts the rest.
    # Fence lines carry the `path:line:col: PSxxxx` shape; a bare count of
    # "PS" also matches the probe fold's informational notes (PS3098),
    # which are the feature working, not a fence.
    # Fence lines carry the `path:line:col: PSxxxx` shape; a bare count of
    # "PS" also matches the probe fold's informational notes (PS3098),
    # which are the feature working, not a fence.
    assert sum(1 for line in proc.stderr.splitlines() if ".py:" in line and ": PS" in line) == 3
    # The closed-literal diversion exemption (#1939): tables in importing
    # modules no longer exile into the entry, so two binding-site fences
    # leave the count - 63 -> 61.
    assert "(and 57 more fences)" in proc.stderr


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_jwt_compat_roundtrip_matches_real_pyjwt(tmp_path: Path) -> None:
    package = FIXTURE / "jwtapp"
    out = tmp_path / "jwtapp-bin"
    proc = run_cli(
        "compile",
        str(package),
        "--run",
        "--call",
        "jwtapp.main.probe",
        "--args",
        "[]",
        "-o",
        str(out),
        "--skip-check",
    )
    assert proc.returncode == 0, proc.stderr

    oracle = subprocess.run(
        [
            sys.executable,
            "-W",
            "ignore",
            "-c",
            "import jwt\n"
            "t = jwt.encode({'exp': '2000000000', 'sub': 'u1'}, 'secret', algorithm='HS256')\n"
            "d = jwt.decode(t, 'secret', algorithms=['HS256'])\n"
            "print(t)\n"
            "print(f\"{d['sub']}:{d['exp']}\")",
        ],
        env={"PYTHONPATH": str(TOP100), "PATH": os.environ.get("PATH", "")},
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout == oracle.stdout
