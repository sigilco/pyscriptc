"""The three-argument getattr: compile-time resolution of the default.

A compiled object's shape is fixed, so `getattr(obj, name, default)`
resolves statically, mirroring the position the probe fold already takes
for hasattr: a present attribute answers the ordinary read (the default
is dead code), an absent one answers the default's own expression typed
as the default. The one genuinely dynamic shape - a class defining
`__getattr__`, whose hook may raise AttributeError for this name as a
runtime fact - keeps refusing with a named diagnostic.
"""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case

_BASE = """from __future__ import annotations


class Snapshot:
    shares: float
    count: int

    def __init__(self, shares: float, count: int) -> None:
        self.shares = shares
        self.count = count
"""


def test_present_attribute_answers_the_read_not_the_default(tmp_path: Path) -> None:
    source = (
        _BASE
        + """

def probe() -> int:
    s: Snapshot = Snapshot(0.5, 3)
    print(getattr(s, "shares", 0.0))
    print(getattr(s, "count", 0))
    return 0
"""
    )
    path = write_case(tmp_path, "present.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_absent_attribute_answers_the_default(tmp_path: Path) -> None:
    source = (
        _BASE
        + """

def probe() -> int:
    s: Snapshot = Snapshot(0.5, 3)
    got: float = getattr(s, "model_shares", 1.5)
    print(got)
    label: str = getattr(s, "name", "fallback")
    print(label)
    return 0
"""
    )
    path = write_case(tmp_path, "absent.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_the_hermes_idiom_of_getattr_or_empty(tmp_path: Path) -> None:
    source = (
        _BASE
        + """

def probe() -> int:
    s: Snapshot = Snapshot(0.5, 3)
    print(getattr(s, "missing", 0) or 7)
    print(getattr(s, "count", 0) or 7)
    return 0
"""
    )
    path = write_case(tmp_path, "idiom.py", source)
    got = compile_run(tmp_path, path, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "probe")


def test_a_getattr_hook_class_keeps_refusing(tmp_path: Path) -> None:
    source = (
        _BASE
        + """
    def __getattr__(self, name: str) -> int:
        return 4

def probe() -> int:
    s: Snapshot = Snapshot(0.5, 3)
    print(getattr(s, "whatever", 9))
    return 0
"""
    )
    path = write_case(tmp_path, "hooked.py", source)
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "out.ll"))
    assert got.returncode == 3, got.stderr
    assert "PS2003" in got.stderr, got.stderr
    assert "__getattr__" in got.stderr, got.stderr
