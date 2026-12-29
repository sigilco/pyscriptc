# SPDX-License-Identifier: Apache-2.0
"""Static guards for the Windows parity battery's platform-shaped rows."""

import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("win_parity", ROOT / "scripts" / "win_parity.py")
assert SPEC is not None and SPEC.loader is not None
win_parity = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(win_parity)


def test_windows_only_rows_join_the_windows_battery_not_the_shared_one() -> None:
    shared = {name for name, _ in win_parity.CASES}
    windows_only = {name for name, _ in win_parity.WINDOWS_ONLY_CASES}
    battery = {name for name, _ in win_parity.BATTERY_CASES}
    assert shared.isdisjoint(windows_only)
    assert battery == shared | windows_only
    assert {"inputuse", "winpaths", "errnos", "subreturn"} <= windows_only


def test_windows_probe_sources_are_valid_python() -> None:
    for name, source in win_parity.WINDOWS_ONLY_CASES:
        ast.parse(source, filename=f"probe_{name}.py")


def test_fixed_windows_expectations_record_verbatim_bytes(tmp_path: Path) -> None:
    win_parity.record_oracle("winpaths", "", tmp_path)
    assert (tmp_path / "oracle.stdout").read_bytes() == win_parity.CASE_EXPECTED["winpaths"][0]
    assert (tmp_path / "oracle.rc").read_text(encoding="utf-8") == "0"
    assert win_parity.CASE_EXPECTED["winpaths"][0].endswith(b"\\\\x\\\\y')\n")


def test_input_and_helper_rows_have_harness_inputs() -> None:
    assert win_parity.CASE_INPUT["inputuse"].endswith(b"\n")
    assert "TerminateProcess" in win_parity.CASE_HELPERS["subreturn"]
