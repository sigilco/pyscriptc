"""Cross-compilation plumbing: --driver/--target rules and the zig link path."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import pytest
from tests.test_spike import ROOT

from pyscriptc import zigshim
from pyscriptc.cli import _apply_env_defaults, _require_toolchain, _resolve_default_driver
from pyscriptc.errors import IRError
from pyscriptc.llvm import link_binary

HELLO_LL = ROOT / "packaging" / "zig" / "hello.ll"


def _zig_works(monkeypatch: pytest.MonkeyPatch) -> None:
    """The `zig` candidate on PATH probes as runnable (the tests fake the path)."""
    monkeypatch.setattr(zigshim, "zig_version", lambda _path: "0.17.0")


def _is_pe(path: Path) -> bool:
    data = path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return False
    pe_offset = int.from_bytes(data[0x3C:0x40], "little")
    return len(data) >= pe_offset + 4 and data[pe_offset : pe_offset + 4] == b"PE\0\0"


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
def test_cross_compile_windows_x86_64(tmp_path: Path) -> None:
    out = tmp_path / "hello_x64.exe"
    link_binary(HELLO_LL, out, driver="zig", target="x86_64-windows-gnu")
    assert out.is_file()
    assert _is_pe(out)


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
def test_cross_compile_windows_aarch64(tmp_path: Path) -> None:
    out = tmp_path / "hello_arm64.exe"
    link_binary(HELLO_LL, out, driver="zig", target="aarch64-windows-gnu")
    assert out.is_file()
    assert _is_pe(out)


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
def test_cli_windows_target_defaults_to_exe_suffix(tmp_path: Path) -> None:
    from pyscriptc.cli import main

    src = tmp_path / "test.py"
    src.write_text("print(42)\n")
    out = tmp_path / "myprog"
    ret = main(
        ["compile", str(src), "--emit", "bin", "-o", str(out), "--target", "x86_64-windows-gnu", "--driver", "zig"]
    )
    assert ret == 0
    exe = tmp_path / "myprog.exe"
    assert exe.is_file()
    assert _is_pe(exe)


def test_target_requires_zig_driver(tmp_path: Path) -> None:
    with pytest.raises(IRError, match="--target requires --driver zig"):
        link_binary(HELLO_LL, tmp_path / "h", driver="clang", target="aarch64-macos")


@pytest.mark.linux_container
@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
def test_zig_driver_host_build_runs(tmp_path: Path) -> None:
    out = tmp_path / "hello-zig"
    link_binary(HELLO_LL, out, driver="zig")
    import subprocess

    got = subprocess.run([str(out)], capture_output=True, text=True)
    assert got.stdout == "42\n"


@pytest.mark.linux_container
@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
@pytest.mark.skipif(sys.platform != "linux", reason="running Linux ELF binaries requires Linux")
def test_zig_target_musl_builds(tmp_path: Path) -> None:
    out = tmp_path / "hello-musl"
    link_binary(HELLO_LL, out, driver="zig", target="x86_64-linux-musl")
    import subprocess

    got = subprocess.run([str(out)], capture_output=True, text=True)
    assert got.stdout == "42\n"


def test_default_driver_prefers_zig_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_which(cmd: str) -> str | None:
        if cmd in ("zig", "clang"):
            return f"/usr/bin/{cmd}"
        return None

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(sys, "platform", "darwin")
    _zig_works(monkeypatch)
    assert _resolve_default_driver() == "zig"


def test_default_driver_falls_back_to_clang_when_zig_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_which(cmd: str) -> str | None:
        if cmd == "clang":
            return "/usr/bin/clang"
        return None

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(sys, "platform", "darwin")
    # ziglang is a hard dependency now, so a missing PATH entry no longer
    # means zig is absent: the wheel resolution would still find it.
    # Simulating a zig-less host means breaking the wheel resolution too.
    monkeypatch.setattr(zigshim, "resolve_zig", lambda: None)
    assert _resolve_default_driver() == "clang"


def test_default_driver_returns_none_when_neither_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(zigshim, "resolve_zig", lambda: None)
    assert _resolve_default_driver() is None


def test_default_driver_prefers_zig_when_target_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(sys, "platform", "linux")
    assert _resolve_default_driver(target="x86_64-windows") == "zig"
    assert _resolve_default_driver(target="aarch64-linux-gnu.2.39") == "zig"


def test_default_driver_prefers_zig_on_win32(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(sys, "platform", "win32")
    assert _resolve_default_driver() == "zig"


def test_apply_env_defaults_resolution_hierarchy(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_which(cmd: str) -> str | None:
        return f"/usr/bin/{cmd}" if cmd in ("zig", "clang") else None

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(sys, "platform", "darwin")
    _zig_works(monkeypatch)
    monkeypatch.delenv("PYSC_CC", raising=False)
    monkeypatch.delenv("PYSC_TARGET", raising=False)
    monkeypatch.delenv("PYSC_LINKER", raising=False)

    # 1. Default with zig on PATH: resolves to zig
    args = argparse.Namespace(driver=None, linker=None, target=None)
    _apply_env_defaults(args)
    assert args.driver == "zig"

    # 2. PYSC_CC env var overrides default
    monkeypatch.setenv("PYSC_CC", "clang")
    args = argparse.Namespace(driver=None, linker=None, target=None)
    _apply_env_defaults(args)
    assert args.driver == "clang"

    # 3. Explicit --driver flag wins over PYSC_CC
    args = argparse.Namespace(driver="zig", linker=None, target=None)
    _apply_env_defaults(args)
    assert args.driver == "zig"

    # 4. Target from PYSC_TARGET sets target and prefers zig
    monkeypatch.delenv("PYSC_CC", raising=False)
    monkeypatch.setenv("PYSC_TARGET", "x86_64-windows")
    args = argparse.Namespace(driver=None, linker=None, target=None)
    _apply_env_defaults(args)
    assert args.target == "x86_64-windows"
    assert args.driver == "zig"


def test_default_driver_prefers_clang_when_sanitizer_requested(monkeypatch: pytest.MonkeyPatch) -> None:
    """`zig cc` compiles with -fsanitize= but ships no linkable ASan runtime.

    A sanitizer build must therefore keep the clang default instead of the
    zig preference, or the link dies with `undefined symbol: ___asan_init`.
    """

    def fake_which(cmd: str) -> str | None:
        return f"/usr/bin/{cmd}" if cmd in ("zig", "clang") else None

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(sys, "platform", "darwin")
    _zig_works(monkeypatch)
    assert _resolve_default_driver(sanitize=["address"]) == "clang"
    assert _resolve_default_driver(sanitize=["address", "undefined"]) == "clang"
    assert _resolve_default_driver(sanitize=[]) == "zig"


def test_apply_env_defaults_sanitize_overrides_zig_preference(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("zig", "clang") else None)
    monkeypatch.setattr(sys, "platform", "darwin")
    _zig_works(monkeypatch)
    monkeypatch.delenv("PYSC_CC", raising=False)
    monkeypatch.delenv("PYSC_TARGET", raising=False)
    monkeypatch.delenv("PYSC_SANITIZE", raising=False)

    args = argparse.Namespace(driver=None, linker=None, target=None, sanitize="address")
    _apply_env_defaults(args)
    assert args.driver == "clang"

    args = argparse.Namespace(driver=None, linker=None, target=None, sanitize=None)
    _apply_env_defaults(args)
    assert args.driver == "zig"


def test_require_toolchain_diagnostics_mention_ziglang(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)

    # Neither toolchain found
    args_none = argparse.Namespace(run=True, emit="bin", driver=None)
    with pytest.raises(IRError) as excinfo:
        _require_toolchain(args_none)
    msg = str(excinfo.value)
    assert "no C toolchain found on PATH" in msg
    assert "neither zig nor clang" in msg
    assert "pip install ziglang" in msg
    assert "winget install zig" in msg
    assert "brew install zig" in msg
    assert "pyscriptc doctor" in msg

    # Explicit zig driver missing
    args_zig = argparse.Namespace(run=True, emit="bin", driver="zig")
    with pytest.raises(IRError) as excinfo_zig:
        _require_toolchain(args_zig)
    msg_zig = str(excinfo_zig.value)
    assert "zig not found on PATH" in msg_zig
    assert "pip install ziglang" in msg_zig


def test_require_toolchain_hint_leads_with_the_tool_command_on_a_tool_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On a uv/pipx tool install, `pip install ziglang` cannot reach the tool env.

    The refusal must lead with the reinstall command instead of a `pip
    install` that lands in an environment the tool never sees (issue #1291).
    """
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr("pyscriptc.doctor.install_shape", lambda: "tool")

    args = argparse.Namespace(run=True, emit="bin", driver=None)
    with pytest.raises(IRError) as excinfo:
        _require_toolchain(args)
    msg = str(excinfo.value)
    assert "uv tool install pyscriptc --with ziglang --force" in msg
    # The generic pip route stays listed behind the shaped one, not leading.
    assert "pip install ziglang" in msg
    assert msg.index("uv tool install pyscriptc --with ziglang --force") < msg.index("pip install ziglang")


def test_doctor_reports_the_shape_aware_toolchain_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    """doctor --json carries the actionable fix for the missing toolchain."""
    from pyscriptc import doctor

    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(doctor, "install_shape", lambda: "tool")
    monkeypatch.setattr(zigshim, "resolve_zig", lambda: None)
    info = doctor.gather()
    assert info["toolchain"]["found"] is False
    assert "uv tool install pyscriptc --with ziglang --force" in info["toolchain"]["fix"]
    # The machine-readable form is the bare command, without the prose.
    assert info["toolchain"]["command"] == "uv tool install pyscriptc --with ziglang --force"
    text = doctor.render(info)
    assert "toolchain:      missing" in text
    assert "uv tool install pyscriptc --with ziglang --force" in text

    # A found toolchain renders as ok, with no command in the line.
    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/clang")
    info_ok = doctor.gather()
    assert info_ok["toolchain"]["found"] is True
    assert "ok" == doctor.render(info_ok).splitlines()[6].split(":", 1)[1].strip()


def test_default_driver_prefers_the_wheel_zig(monkeypatch: pytest.MonkeyPatch) -> None:
    """A wheel-only install (ziglang importable, no zig on PATH) defaults to zig."""
    from pyscriptc import zigshim

    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(zigshim, "resolve_zig", lambda: "/home/u/.cache/pyscriptc/shim/zig")
    monkeypatch.setattr(zigshim, "probe_zig", lambda _path: True)
    assert _resolve_default_driver() == "zig"
    from pyscriptc import doctor

    assert doctor.default_driver() == "zig"
    # Without the wheel either, the answer stays None/clang as before.
    monkeypatch.setattr(zigshim, "resolve_zig", lambda: None)
    assert _resolve_default_driver() is None


def test_require_toolchain_selects_the_ziglang_shim_when_nothing_else_resolves(monkeypatch: pytest.MonkeyPatch) -> None:
    """A wheel-only install has no zig or clang on PATH; the shim must be picked, not PS0001."""
    on_path: list[bool] = []
    monkeypatch.setattr(shutil, "which", lambda cmd: "/shim/zig" if cmd == "zig" and on_path else None)
    monkeypatch.setattr(zigshim, "ensure_on_path", lambda: on_path.append(True) or True)
    _zig_works(monkeypatch)
    args = argparse.Namespace(run=True, emit="bin", driver=None)
    _require_toolchain(args)
    assert args.driver == "zig"


def test_native_windows_host_refuses_clang_emitted_programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A native Windows compile under the clang driver fails with PS4305 (#420).

    clang on Windows compiles against the MSVC headers, where the runtime's
    POSIX surface is missing; zig targets x86_64-windows-gnu natively and is
    the working lane, so the refusal names it.
    """
    from pyscriptc.emit.llvm import _driver

    monkeypatch.setattr(_driver.sys, "platform", "win32")
    with pytest.raises(IRError) as excinfo:
        link_binary(HELLO_LL, tmp_path / "hello.exe", driver="clang")
    message = str(excinfo.value)
    assert "PS4305" in message
    assert "MSVC" in message
    assert "zig" in message
    assert "packaging/TOOLCHAIN.md" in message
    assert not (tmp_path / "hello.exe").exists()


def test_native_windows_host_allows_zig_emitted_programs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The zig driver compiles on a win32 host: zig cc targets the gnu triple
    natively, the same one the cross lane compiles for, so the runtime units
    compile exactly as they do in cross compilation."""
    from pyscriptc.emit.llvm import _driver

    monkeypatch.setattr(_driver.sys, "platform", "win32")
    _driver.refuse_windows_host(None, "zig")  # no refusal


def test_native_windows_host_refusal_covers_compile_unit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The asm/obj path is refused under clang too: it links the same POSIX runtime (#420)."""
    from pyscriptc.emit.llvm import _driver

    monkeypatch.setattr(_driver.sys, "platform", "win32")
    with pytest.raises(IRError) as excinfo:
        _driver.compile_unit(HELLO_LL, tmp_path / "hello.o", "obj", driver="clang")
    assert "PS4305" in str(excinfo.value)


def test_unix_host_cross_compiling_a_windows_target_is_unaffected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cross-compiling a Windows target from a Unix host must not hit the refusal (#420)."""
    from pyscriptc.emit.llvm import _driver

    monkeypatch.setattr(_driver.sys, "platform", "darwin")
    _driver.refuse_windows_host("x86_64-windows-gnu")
    _driver.refuse_windows_host(None)


def test_ps4305_is_registered_for_explain() -> None:
    from pyscriptc.diagnostics import explain

    text = explain("PS4305")
    assert text is not None
    assert "PS4305" in text
    assert "Windows" in text


def test_default_driver_falls_back_to_clang_for_an_old_zig(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake_which(cmd: str) -> str | None:
        return f"/usr/bin/{cmd}" if cmd in ("zig", "clang") else None

    monkeypatch.setattr(shutil, "which", fake_which)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(zigshim, "zig_version", lambda _path: "0.14.1")
    assert _resolve_default_driver() == "clang"
    err = capsys.readouterr().err
    assert "0.14.1" in err
    assert "supported range" in err
    assert "falling back to clang" in err


def test_require_toolchain_explicit_zig_rejects_an_old_zig(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda cmd: "/usr/bin/zig" if cmd == "zig" else None)
    monkeypatch.setattr(zigshim, "ensure_on_path", lambda: True)
    monkeypatch.setattr(zigshim, "zig_version", lambda _path: "0.14.1")
    args = argparse.Namespace(run=True, emit="bin", driver="zig")
    with pytest.raises(IRError) as excinfo:
        _require_toolchain(args)
    message = str(excinfo.value)
    assert "0.14.1" in message
    assert zigshim.SUPPORTED_ZIG_RANGE in message
    assert "--driver clang" in message
