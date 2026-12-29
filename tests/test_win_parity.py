# SPDX-License-Identifier: Apache-2.0
"""Static guards for the Windows parity battery's platform-shaped rows."""

import ast
import importlib.util
import inspect
import subprocess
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


def test_native_x64_helper_reuses_the_cross_compiled_fixture(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "helper.exe").write_bytes(b"x64 fixture")

    def fail_run(*args, **kwargs):
        raise AssertionError("the native lane must not recompile the helper fixture")

    monkeypatch.setattr(win_parity.subprocess, "run", fail_run)
    monkeypatch.setattr(win_parity.platform, "machine", lambda: "x86_64")
    assert win_parity.compile_helper("subreturn", tmp_path, native=True) == ""
    assert (tmp_path / "helper.exe").read_bytes() == b"x64 fixture"


def test_native_arm64_helper_reuses_the_cross_compiled_fixture(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "helper-aarch64.exe").write_bytes(b"arm64 fixture")

    def fail_run(*args, **kwargs):
        raise AssertionError("the native lane must not recompile the helper fixture")

    monkeypatch.setattr(win_parity.subprocess, "run", fail_run)
    monkeypatch.setattr(win_parity.platform, "machine", lambda: "ARM64")
    assert win_parity.compile_helper("subreturn", tmp_path, native=True) == ""
    assert (tmp_path / "helper.exe").read_bytes() == b"arm64 fixture"


def test_cross_helper_build_carries_both_windows_architectures(tmp_path: Path, monkeypatch) -> None:
    win_parity._HELPER_TARGET_BUILDS.clear()
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b"fixture")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(win_parity.subprocess, "run", fake_run)
    assert win_parity.compile_helper("subreturn", tmp_path, native=False) == ""
    targets = [cmd[cmd.index("-target") + 1] for cmd in commands]
    assert targets == ["x86_64-windows-gnu", "aarch64-windows-gnu"]


def test_prewarmed_helper_is_not_rebuilt_inside_the_probe(tmp_path: Path, monkeypatch) -> None:
    win_parity._HELPER_TARGET_BUILDS.clear()
    commands = []

    def fake_run(cmd, **kwargs):
        commands.append(cmd)
        Path(cmd[-1]).write_bytes(b"fixture")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(win_parity.subprocess, "run", fake_run)
    assert win_parity.prewarm_helpers(tmp_path) == ""
    assert win_parity.compile_helper("subreturn", tmp_path / "subreturn", native=False) == ""
    targets = [cmd[cmd.index("-target") + 1] for cmd in commands]
    assert targets == ["x86_64-windows-gnu", "aarch64-windows-gnu"]


def test_build_all_prewarms_helpers_before_the_probe_pool() -> None:
    source = inspect.getsource(win_parity.build_all)
    assert source.index("prewarm_helpers(out)") < source.index("ThreadPoolExecutor")
