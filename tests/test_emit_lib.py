"""`--emit lib`: the mobile static-library mode.

Two layers. The CLI layer runs the real compiler and needs no cross
toolchain: the refusals, the flag plumbing, the header/modulemap text and
the emitted IR shape. The archive layer needs a cc with the right sysroot,
so it runs only where one exists (macOS with Xcode: both Apple triples
compile, archive and link-check for real), and it fakes the compiler
everywhere else to pin the argv shapes, the rtcache keys and the exclusion
list.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT, write_case

from pyscriptc.emit.llvm._driver import runtime_dir
from pyscriptc.emitlib import (
    HEADER_NAME,
    LIB_NAME,
    MODULEMAP_NAME,
    MobileToolchain,
    build_library,
    desktop_runtime_sources,
    desktop_toolchain,
    render_header,
    render_modulemap,
    runtime_sources,
    toolchain_for,
)
from pyscriptc.errors import IRError, SpikeError
from pyscriptc.mobile import (
    ANDROID_PAGE_FLAGS,
    MOBILE_EXCLUDED_SOURCES,
    is_mobile_target,
    mobile_target,
)

TRIPLES = (
    "aarch64-apple-ios",
    "aarch64-apple-ios-simulator",
    "aarch64-linux-android",
)
SIM = "aarch64-apple-ios-simulator"
DEVICE = "aarch64-apple-ios"
ANDROID = "aarch64-linux-android"
DESKTOP = "aarch64-linux-gnu"

HELLO = "def main() -> None:\n    print(str(1 + 1))\n\n\nmain()\n"
SUBPROC = 'import subprocess\n\n\ndef main() -> int:\n    return subprocess.run(["ls"]).returncode\n'
OSOPEN = 'import os\n\n\ndef main() -> int:\n    return os.open("x", 0)\n'
OSSYSTEM = 'import os\n\n\ndef main() -> int:\n    return os.system("ls")\n'


def _sdk_present(sdk: str) -> bool:
    if shutil.which("xcrun") is None:
        return False
    proc = subprocess.run(["xcrun", "--sdk", sdk, "--show-sdk-path"], capture_output=True, text=True)
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _sdk_path(sdk: str) -> str:
    return subprocess.run(["xcrun", "--sdk", sdk, "--show-sdk-path"], capture_output=True, text=True).stdout.strip()


needs_xcode = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("clang") is None,
    reason="needs macOS with Xcode clang",
)


@pytest.fixture
def no_ndk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYSC_ANDROID_NDK", raising=False)
    monkeypatch.delenv("PYSC_ANDROID_API", raising=False)


@pytest.fixture
def isolated_rt_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "rt"
    monkeypatch.setenv("PYSC_RT_CACHE_DIR", str(root))
    monkeypatch.delenv("PYSC_NO_RT_CACHE", raising=False)
    return root


def compile_cli(
    tmp_path: Path, source_path: Path, *flags: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    from tests.test_gates import ENV

    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(source_path), *flags],
        cwd=ROOT,
        env={**ENV, **(env or {})},
        capture_output=True,
        text=True,
    )


# --- the refusals (no toolchain needed) ---


@pytest.mark.parametrize("triple", TRIPLES)
def test_emit_bin_refuses_mobile_triples(tmp_path: Path, triple: str) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "bin", "--target", triple, "--skip-check")
    assert got.returncode == 1, got.stderr
    assert got.stderr.startswith("PS4101:")
    assert "--emit lib" in got.stderr


def test_run_refuses_mobile_triples(tmp_path: Path) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--run", "--target", ANDROID, "--skip-check")
    assert got.returncode == 1, got.stderr
    assert "PS4101" in got.stderr


# --- the desktop lane (issue #2368): zig + host ar, no mobile policy ---


def test_desktop_toolchain_pairs_zig_cc_with_zig_ar() -> None:
    chain = desktop_toolchain(None, "zig")
    assert chain.cc == ("zig", "cc")
    assert chain.archive == ("zig", "ar", "rcs")
    assert chain.target_flags == ()


def test_desktop_toolchain_cross_target_threads_the_triple() -> None:
    chain = desktop_toolchain(DESKTOP, "zig")
    assert chain.target_flags == ("-target", DESKTOP)


def test_desktop_toolchain_plain_driver_uses_system_ar() -> None:
    chain = desktop_toolchain(None, "gcc")
    assert chain.cc == ("gcc",)
    assert chain.archive == ("ar", "rcs")


def test_desktop_runtime_sources_drop_the_island_by_default() -> None:
    names = [source.name for source in desktop_runtime_sources(False)]
    assert "ps_island.c" not in names
    names = [source.name for source in desktop_runtime_sources(True)]
    assert "ps_island.c" in names
    # unlike the mobile surface nothing else is excluded: the desktop
    # archive carries the subprocess and server runtimes.
    assert "ps_sub.c" in names


def test_wasm_runtime_sources_match_the_binary_exclusions() -> None:
    names = [source.name for source in desktop_runtime_sources(False, "wasm32-wasi-musl")]
    for excluded in ("ps_sub.c", "ps_aproc.c", "ps_popen.c", "ps_mix.c", "ps_sock.c", "ps_stream.c", "ps_island.c"):
        assert excluded not in names
    assert "rt_wasm.c" in names


def test_wasm_desktop_toolchain_uses_the_pinned_wasi_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pyscriptc.wasisdk.clang", lambda: "/sdk/bin/clang")
    monkeypatch.setattr("pyscriptc.wasisdk.llvm_ar", lambda: "/sdk/bin/llvm-ar")
    chain = desktop_toolchain("wasm32-wasi-musl", "zig")
    assert chain.cc == ("/sdk/bin/clang",)
    assert chain.archive == ("/sdk/bin/llvm-ar", "rcs")
    assert chain.target_flags[:2] == ("-target", "wasm32-wasip1")
    assert "+exception-handling" in chain.target_flags


def test_wasm_component_library_target_is_refused() -> None:
    with pytest.raises(IRError, match="browser-library target"):
        desktop_toolchain("wasm32-wasip2", "zig")


def test_wasm_library_explicit_non_zig_driver_is_refused() -> None:
    with pytest.raises(IRError, match="--target requires --driver zig"):
        desktop_toolchain("wasm32-wasi-musl", "clang")


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
def test_wasm_library_refuses_a_subprocess_export_before_archiving(tmp_path: Path) -> None:
    path = write_case(
        tmp_path, "bad.py", 'import subprocess\n\ndef run() -> int:\n    return subprocess.run(["echo"]).returncode\n'
    )
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", "wasm32-wasi-musl", "--skip-check", "-o", str(out))
    assert got.returncode == 1
    assert "target wasm32-wasi-musl refuses ps_sub*" in got.stderr
    assert not (out / LIB_NAME).exists()
    assert not (out / "libpyscriptc.wasm").exists()


def test_refusal_precedes_lowering(tmp_path: Path) -> None:
    """The refusal fires before lowering, so a fenced script still gets PS4101."""
    fenced = "from typing import Any\n\n\ndef f(x: Any) -> int:\n    return 1\n"
    path = write_case(tmp_path, "fenced.py", fenced)
    got = compile_cli(tmp_path, path, "--emit", "bin", "--target", SIM, "--skip-check")
    assert got.returncode == 1, got.stderr
    assert "PS4101" in got.stderr


def test_explain_documents_the_refusal() -> None:
    from pyscriptc.diagnostics import DIAGNOSTICS

    assert "PS4101" in DIAGNOSTICS


def test_zig_driver_is_refused_for_lib(tmp_path: Path, no_ndk) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", SIM, "--driver", "zig", "--skip-check")
    assert got.returncode == 1, got.stderr
    assert "sysroot" in got.stderr


def test_android_without_ndk_names_the_env_var(tmp_path: Path, no_ndk) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", ANDROID, "--skip-check")
    assert got.returncode == 1, got.stderr
    assert "PYSC_ANDROID_NDK" in got.stderr


def test_android_api_must_be_an_int(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_ANDROID_NDK", "/nonexistent-ndk")
    monkeypatch.setenv("PYSC_ANDROID_API", "not-a-number")
    with pytest.raises(SpikeError, match="PYSC_ANDROID_API"):
        toolchain_for(mobile_target(ANDROID))


def test_android_api_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYSC_ANDROID_NDK", "/nonexistent-ndk")
    monkeypatch.setenv("PYSC_ANDROID_API", "19")
    with pytest.raises(SpikeError, match="21"):
        toolchain_for(mobile_target(ANDROID))


def test_android_page_flags_are_the_play_requirement() -> None:
    """The 16 KB alignment pair a shared-object link needs on Android 15+."""
    assert ANDROID_PAGE_FLAGS == [
        "-Wl,-z,max-page-size=16384",
        "-Wl,-z,common-page-size=16384",
    ]


def _fake_ndk(root: Path) -> Path:
    """An NDK root with a real sysroot layout and a clang that just records argv.

    The clang shim drops `--sysroot` so the host SDK supplies the headers;
    the test asserts argv shape and the post-build note, not Android codegen.
    """
    tag = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
    prebuilt = root / "ndk" / "toolchains" / "llvm" / "prebuilt" / tag
    (prebuilt / "sysroot" / "usr").mkdir(parents=True)
    real_cc = shutil.which("clang") or shutil.which("cc")
    assert real_cc, "no host cc for the fake NDK"
    (prebuilt / "bin").mkdir(parents=True, exist_ok=True)
    shim = "\n".join(
        [
            "#!/usr/bin/env python3",
            "import os, subprocess, sys",
            "args = sys.argv[1:]",
            "clean = []",
            "skip = False",
            "for arg in args:",
            "    if skip:",
            "        skip = False",
            "        continue",
            "    if arg == '--sysroot':",
            "        skip = True",
            "        continue",
            "    if arg.startswith('--sysroot='):",
            "        continue",
            "    if arg.startswith('--target='):",
            "        continue",
            "    clean.append(arg)",
            f"os.execv({real_cc!r}, [{real_cc!r}, *clean])",
        ]
    )
    clang = prebuilt / "bin" / "clang"
    clang.write_text(shim + "\n", encoding="utf-8")
    clang.chmod(0o755)
    ar = prebuilt / "bin" / "llvm-ar"
    ar.write_text('#!/bin/sh\nexec ar "$@"\n', encoding="utf-8")
    ar.chmod(0o755)
    return root / "ndk"


def _fake_zig(root: Path) -> Path:
    """A `zig` shim that drops `-target` so build-obj compiles host objects.

    The fake-NDK illusion links and runs the archive on the host: the clang
    shim already drops `--target`/`--sysroot` for the C units, but the
    runtime's zig units compile through `zig build-obj`, which honors the
    triple honestly - the objects come out aarch64 and the host link rejects
    them. The shim applies the same illusion to the zig lane. It does not
    weaken what the receipt proves: the pipeline mechanics (units compile,
    archive assembles, consumer links and calls) are target-independent, and
    the real cross-compile is CI's mobile lane with the true NDK.
    """
    bin_dir = root / "fakezig" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim = "\n".join(
        [
            "#!/usr/bin/env python3",
            "import os, sys",
            "args = sys.argv[1:]",
            "clean = []",
            "skip = False",
            "for arg in args:",
            "    if skip:",
            "        skip = False",
            "        continue",
            "    if arg == '-target':",
            "        skip = True",
            "        continue",
            "    clean.append(arg)",
            f"os.execv({sys.executable!r}, [{sys.executable!r}, '-m', 'ziglang', *clean])",
        ]
    )
    zig = bin_dir / "zig"
    zig.write_text(shim + "\n", encoding="utf-8")
    zig.chmod(0o755)
    return bin_dir


def _host_illusion_env(root: Path) -> dict[str, str]:
    """The fake-NDK environment extended with the host-object zig shim."""
    return {
        "PYSC_ANDROID_NDK": str(_fake_ndk(root)),
        "PATH": f"{_fake_zig(root)}:/usr/bin:/bin",
    }


def test_android_build_prints_the_page_flag_note(tmp_path: Path) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    out = tmp_path / "lib"
    got = compile_cli(
        tmp_path,
        path,
        "--emit",
        "lib",
        "--target",
        ANDROID,
        "--skip-check",
        "-o",
        str(out),
        env={"PYSC_ANDROID_NDK": str(_fake_ndk(tmp_path))},
    )
    assert got.returncode == 0, got.stderr
    assert "-Wl,-z,max-page-size=16384" in got.stdout


# --- the pure surfaces: header, modulemap, registry, exclusions ---


def test_header_documents_the_init_entry() -> None:
    text = render_header()
    assert "pyscriptc_init" in text
    assert "pyscriptc_main" in text
    assert text.count('visibility("default")') == 2


def test_modulemap_wraps_the_header() -> None:
    text = render_modulemap()
    assert "module pyscriptc {" in text
    assert HEADER_NAME in text


def test_mobile_registry_resolves_the_three_triples() -> None:
    for triple in TRIPLES:
        assert is_mobile_target(triple)
        assert mobile_target(triple).name == triple
    assert not is_mobile_target(DESKTOP)
    assert not is_mobile_target(None)
    assert not is_mobile_target("x86_64-apple-macos")


def test_runtime_sources_exclude_the_mobile_hostile_files() -> None:
    runtime = runtime_dir()
    names = [path.name for path in runtime_sources(mobile_target(SIM))]
    for excluded in MOBILE_EXCLUDED_SOURCES:
        assert excluded not in names
    assert "ps_island.c" not in names
    assert "ps_rt.c" in names
    # excluded for mobile only, not deleted
    assert (runtime / "ps_sub.c").is_file()
    assert (runtime / "ps_osfd.c").is_file()


# --- target-aware fences: excluded runtime never reaches the archive ---


@pytest.mark.parametrize(
    "source,surface",
    [(SUBPROC, "subprocess.run"), (OSOPEN, "os.open"), (OSSYSTEM, "os.system")],
)
def test_mobile_compile_fences_the_excluded_runtime(tmp_path: Path, source: str, surface: str) -> None:
    """A call whose symbol the mobile archive drops fences at compile time."""
    path = write_case(tmp_path, "app.py", source)
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", SIM, "--skip-check")
    assert got.returncode == 3, got.stderr
    assert "PS2001" in got.stderr
    assert surface in got.stderr
    assert "mobile target" in got.stderr
    # the build never produced an archive with a dangling symbol
    assert not list(tmp_path.rglob("*.a"))


@pytest.mark.parametrize("source", [SUBPROC, OSOPEN, OSSYSTEM])
def test_desktop_compile_still_lowers_the_same_source(tmp_path: Path, source: str) -> None:
    """Without a mobile target the very same code lowers untouched."""
    path = write_case(tmp_path, "app.py", source)
    got = compile_cli(tmp_path, path, "--emit", "llvm", "--skip-check")
    assert got.returncode == 0, got.stderr


def test_excluded_symbols_cover_both_excluded_files() -> None:
    from pyscriptc.mobile import MOBILE_EXCLUDED_SYMBOLS

    assert set(MOBILE_EXCLUDED_SYMBOLS) == {
        "ps_sub_run",
        "ps_sub_call",
        "ps_sub_check_call",
        "ps_aproc_new",
        "ps_aproc_stdout",
        "ps_aproc_stderr",
        "ps_os_system",
        "ps_os_open",
        "ps_os_close",
        "ps_os_read",
        "ps_os_write",
        "ps_os_fstat",
        "ps_os_lstat",
        "ps_os_utime",
        "ps_os_pipe",
        "ps_os_dup",
        "ps_os_dup2",
        "ps_sock_new",
        "ps_sock_setsockopt_reuseaddr",
        "ps_sock_bind",
        "ps_sock_listen",
        "ps_sock_accept",
        "ps_sock_getsockname",
        "ps_sock_peer_host",
        "ps_sock_peer_port",
        "ps_sock_connect",
        "ps_sock_connect_nb",
        "ps_sock_connect_done",
        "ps_sock_recv",
        "ps_sock_send",
        "ps_sock_sendall",
        "ps_sock_close",
        "ps_sock_fileno",
        "ps_sock_fd",
        "ps_sock_wrap",
        # The asyncio stream surface (issue #1281) lives in ps_stream.c and
        # rides the same socket, so the sandbox fences it the same way.
        "ps_stream_open",
        "ps_stream_connect_park",
        "ps_stream_park",
        "ps_stream_want",
        "ps_stream_read",
        "ps_stream_readline",
        "ps_stream_readexactly",
        "ps_stream_write_buf",
        "ps_stream_drain",
        "ps_stream_close",
        "ps_stream_wait_closed",
        # The asyncio server surface (issue #1281, slice 2), same file, same fence.
        "ps_server_accepted",
        "ps_server_callback",
        "ps_server_close",
        "ps_server_closed",
        "ps_server_is_serving",
        "ps_server_open",
        "ps_server_park",
        "ps_server_port",
        "ps_server_set_callback",
        "ps_server_socket",
        "ps_httpsrv_new",
        "ps_httpsrv_shutdown",
        "ps_httpsrv_host",
        "ps_httpsrv_port",
        "ps_httpsrv_serve_one",
        "ps_httpsrv_finish",
        "ps_httpsrv_close",
        "ps_httpsrv_stopped",
        "ps_httpresp_new",
        "ps_httpresp_send_response",
        "ps_httpresp_send_header",
        "ps_httpresp_end_headers",
        "ps_httpresp_wfile_write",
        "ps_httpresp_wfile_flush",
        "ps_httpresp_wfile",
        "ps_httpresp_status",
        "ps_httpreq_method",
        "ps_httpreq_path",
        "ps_httpreq_body",
        "ps_httpreq_header",
        "ps_httpreq_header_hit",
        "ps_httpreq_headers",
        "ps_httpreq_rfile",
        "ps_httpreq_rfile_read",
        # The sync Popen child handle (issue #1345), same fence: the app
        # sandbox has no fork/exec.
        "ps_popen_new",
        "ps_popen_pid",
        "ps_popen_poll",
        "ps_popen_reaped",
        "ps_popen_wait",
        "ps_popen_signal",
        "ps_popen_terminate",
        "ps_popen_kill",
        "ps_popen_pipe",
        "ps_pipe_read",
        "ps_pipe_out_readline",
        "ps_pipe_write",
        "ps_pipe_flush",
        "ps_pipe_close",
        "ps_pipe_text_read",
        "ps_pipe_text_readline",
        "ps_pipe_text_write",
    }


@pytest.mark.parametrize("source_name", ["ps_sock.c", "ps_http_server.c"])
def test_the_excluded_symbols_cover_the_excluded_file(source_name: str) -> None:
    """The symbol table is the whole truth the guard checks against: every
    `ps_*` symbol the excluded file defines must be in
    MOBILE_EXCLUDED_SYMBOLS, or a mobile call naming it would skip the
    fence and die as an undefined symbol at link (issue #1270's
    ps_sock_getsockname/peer_host/peer_port were exactly that hole).
    """
    import re

    from pyscriptc.mobile import MOBILE_EXCLUDED_SYMBOLS

    text = (runtime_dir() / source_name).read_text(encoding="utf-8")
    defined = {
        match.group(1) for match in re.finditer(r"^(?:void \*?|int64_t )\**\s*(ps_\w+)\(", text, flags=re.MULTILINE)
    }
    assert defined, f"{source_name}: no ps_* definitions found"
    missing = sorted(defined - set(MOBILE_EXCLUDED_SYMBOLS))
    assert not missing, f"{source_name} defines symbols the mobile guard does not fence: {missing}"


def test_the_stream_symbols_cover_the_stream_file() -> None:
    """The asyncio stream surface (issue #1281) lives in the excluded
    ps_stream.c, so every `ps_*` symbol it defines must be fenced the same
    way: a mobile call naming one would skip the fence and die as an
    undefined symbol at link.
    """
    import re

    from pyscriptc.mobile import MOBILE_EXCLUDED_SYMBOLS

    text = (runtime_dir() / "ps_stream.c").read_text(encoding="utf-8")
    defined = {
        match.group(1) for match in re.finditer(r"^(?:void \*?|int64_t )\**\s*(ps_\w+)\(", text, flags=re.MULTILINE)
    }
    assert defined, "ps_stream.c: no ps_* definitions found"
    missing = sorted(defined - set(MOBILE_EXCLUDED_SYMBOLS))
    assert not missing, f"ps_stream.c defines symbols the mobile guard does not fence: {missing}"


# --- the emitted IR shape (in-process emitter, no cross toolchain) ---


def _lower_library(tmp_path: Path, source: str, name: str = "mod.py") -> str:
    """Lower `source` and emit its library-shaped LLVM text."""
    from pyscriptc.emit.llvm import emit_llvm
    from pyscriptc.lower import lower_source

    path = write_case(tmp_path, name, source)
    module = lower_source(source, str(path))
    return emit_llvm(module, None, [], library=True)


def test_library_ll_defines_pyscriptc_main_and_hides_the_rest(tmp_path: Path) -> None:
    ll = _lower_library(tmp_path, HELLO)
    assert "define i32 @main(" not in ll
    assert "define i32 @pyscriptc_main()" in ll
    assert "declare i32 @pyscriptc_init()" in ll
    assert "define hidden void @ps.user.main(" in ll


def test_noop_module_still_gets_the_entry(tmp_path: Path) -> None:
    """A definition-only module defines pyscriptc_main anyway: the ABI is unconditional."""
    ll = _lower_library(tmp_path, "def add(a: int, b: int) -> int:\n    return a + b\n")
    assert "define i32 @pyscriptc_main()" in ll
    assert "define hidden i64 @add(" in ll


def test_default_llvm_emission_is_untouched(tmp_path: Path) -> None:
    """The default emission has no library markers: no main, no hidden, no init call."""
    from pyscriptc.emit.llvm import emit_llvm
    from pyscriptc.lower import lower_source

    source = "def add(a: int, b: int) -> int:\n    return a + b\n"
    path = write_case(tmp_path, "plain.py", source)
    module = lower_source(source, str(path))
    ll = emit_llvm(module)
    assert "define i64 @add(" in ll
    assert "hidden" not in ll
    assert "pyscriptc" not in ll


def test_plain_llvm_emission_is_untouched(tmp_path: Path) -> None:
    """The default `--emit llvm` output has no main and no visibility markers."""
    path = write_case(tmp_path, "mod.py", "def add(a: int, b: int) -> int:\n    return a + b\n")
    got = compile_cli(tmp_path, path, "--emit", "llvm", "--skip-check")
    assert got.returncode == 0, got.stderr
    ll = tmp_path.joinpath("mod.ll").read_text(encoding="utf-8")
    assert "define i64 @add(" in ll
    assert "hidden" not in ll


# --- the archive: fake-cc argv pinning (no cross toolchain needed) ---


@pytest.fixture
def fake_cc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake cc on PATH that records its argv and emits a real host object.

    The stub shells out to the host cc for the object bytes (a one-line C
    file compiled once), so `ar` accepts the members: the shapes are pinned,
    the bytes are not target code. Skipped when the host has no cc, because
    the fixture cannot produce archive members without one.
    """
    if shutil.which("cc") is None:
        pytest.skip("needs a host cc for the stub's object bytes")
    log = tmp_path / "fakecc.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    seed = tmp_path / "seed.c"
    seed.write_text("int pyscriptc_seed(void) { return 1; }\n", encoding="utf-8")
    seed_obj = tmp_path / "seed.o"
    subprocess.run(["cc", "-c", str(seed), "-o", str(seed_obj)], check=True)
    script = bin_dir / "fakecc"
    script.write_text(
        "#!/bin/sh\n"
        'out=""\n'
        'prev=""\n'
        'for arg in "$@"; do\n'
        '  [ "$prev" = "-o" ] && out="$arg"\n'
        '  prev="$arg"\n'
        "done\n"
        f"cp '{seed_obj}' \"$out\"\n"
        'echo "$@" >> "$PYSC_FAKE_CC_LOG"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)

    monkeypatch.setenv("PYSC_FAKE_CC_LOG", str(log))
    # The byte illusion must cover the zig units too: on an Intel macOS host
    # the fake cc emits x86_64 objects while an honest `-target aarch64-ios*`
    # zig object would make Apple's ranlib reject the mixed archive. The real
    # toolchain is architecture-consistent; the fixture is not target code.
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{_fake_zig(tmp_path)}{os.pathsep}{os.environ['PATH']}")

    chain = MobileToolchain(
        cc=("fakecc",),
        target_flags=("-target", "aarch64-fake"),
        archive=("ar", "rcs"),
        archive_output_style="positional",
    )
    monkeypatch.setattr("pyscriptc.emitlib.toolchain_for", lambda target: chain)
    return log


def _log_calls(log: Path) -> list[list[str]]:
    return [shlex.split(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_fake_build_pins_argv_and_artifacts(tmp_path: Path, fake_cc: Path, isolated_rt_cache: Path) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "llvm", "--skip-check")
    assert got.returncode == 0, got.stderr
    ll = tmp_path / "hello.ll"

    out = tmp_path / "libout"
    artifacts = build_library(ll, out, mobile_target(SIM), use_cache=False)
    assert artifacts["archive"].name == LIB_NAME
    assert artifacts["archive"].is_file()
    assert artifacts["header"].is_file()
    assert artifacts["modulemap"].is_file()
    members = subprocess.run(["ar", "t", str(artifacts["archive"])], capture_output=True, text=True)
    names = members.stdout.split()
    assert "hello.o" in names
    for excluded in ("ps_sub.o", "ps_osfd.o", "ps_island.o"):
        assert excluded not in names
    # one compile job per runtime source plus the module unit
    compiles = [argv for argv in _log_calls(fake_cc) if "-c" in argv]
    assert len(compiles) == len(runtime_sources(mobile_target(SIM))) + 1
    for argv in compiles:
        assert "-fvisibility=hidden" in argv
        assert "-target" in argv


def test_fake_build_uses_the_rtcache(tmp_path: Path, fake_cc: Path, isolated_rt_cache: Path) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "llvm", "--skip-check")
    assert got.returncode == 0, got.stderr
    ll = tmp_path / "hello.ll"

    build_library(ll, tmp_path / "one", mobile_target(SIM))
    cold = [argv for argv in _log_calls(fake_cc) if "-c" in argv]
    assert len(cold) > 1

    build_library(ll, tmp_path / "two", mobile_target(SIM))
    warm = [argv for argv in _log_calls(fake_cc) if "-c" in argv][len(cold) :]
    # only the module unit compiles again; the runtime objects came from the cache
    assert len(warm) == 1
    assert str(ll) in warm[0]


def test_rtcache_key_covers_the_library_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stale runtime object (built without the visibility flag) is not reused."""
    from pyscriptc import rtcache

    monkeypatch.setenv("PYSC_RT_CACHE_DIR", str(tmp_path / "rt"))
    monkeypatch.delenv("PYSC_NO_RT_CACHE", raising=False)
    runtime = runtime_dir()
    source = runtime / "ps_argv.c"
    cc = ("clang",)
    plain = rtcache.object_path(source, runtime, list(cc), ["-O2", "-target", "x"])
    library = rtcache.object_path(source, runtime, list(cc), ["-O2", "-fvisibility=hidden", "-target", "x"])
    assert plain != library
    same = rtcache.object_path(source, runtime, list(cc), ["-O2", "-fvisibility=hidden", "-target", "x"])
    assert library == same


# --- the archive: real toolchain (macOS with Xcode) ---


@needs_xcode
@pytest.mark.skipif(not _sdk_present("iphonesimulator"), reason="simulator SDK missing")
def test_simulator_archive_builds_and_link_checks(tmp_path: Path, isolated_rt_cache: Path) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", SIM, "--skip-check", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert (out / LIB_NAME).is_file()
    assert (out / HEADER_NAME).is_file()
    assert (out / MODULEMAP_NAME).is_file()

    main_c = tmp_path / "main.c"
    main_c.write_text(
        "extern int pyscriptc_main(void);\nint main(void) { return pyscriptc_main(); }\n",
        encoding="utf-8",
    )
    sdk = subprocess.run(
        ["xcrun", "--sdk", "iphonesimulator", "--show-sdk-path"], capture_output=True, text=True
    ).stdout.strip()
    main_o = tmp_path / "main.o"
    subprocess.run(
        [
            "clang",
            "-target",
            "aarch64-apple-ios15.0-simulator",
            "-isysroot",
            sdk,
            "-c",
            str(main_c),
            "-o",
            str(main_o),
        ],
        check=True,
    )
    app = tmp_path / "app"
    linked = subprocess.run(
        [
            "clang",
            "-target",
            "aarch64-apple-ios15.0-simulator",
            "-isysroot",
            sdk,
            str(main_o),
            str(out / LIB_NAME),
            "-o",
            str(app),
        ],
        capture_output=True,
        text=True,
    )
    assert linked.returncode == 0, linked.stderr
    arch = subprocess.run(["lipo", "-info", str(app)], capture_output=True, text=True)
    assert "arm64" in arch.stdout


@needs_xcode
@pytest.mark.skipif(not _sdk_present("iphoneos"), reason="device SDK missing")
def test_device_archive_builds(tmp_path: Path, isolated_rt_cache: Path) -> None:
    path = write_case(tmp_path, "hello.py", HELLO)
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", DEVICE, "--skip-check", "-o", str(out))
    assert got.returncode == 0, got.stderr
    members = subprocess.run(["ar", "t", str(out / LIB_NAME)], capture_output=True, text=True)
    names = members.stdout.split()
    assert "hello.o" in names
    for excluded in ("ps_sub.o", "ps_osfd.o", "ps_island.o"):
        assert excluded not in names


@needs_xcode
@pytest.mark.skipif(not _sdk_present("iphonesimulator"), reason="simulator SDK missing")
def test_archive_exports_only_the_documented_entry(tmp_path: Path, isolated_rt_cache: Path) -> None:
    """The exported surface is pyscriptc_init plus pyscriptc_main, nothing else.

    Checked on a linked dylib: a raw Mach-O archive still lists private-extern
    symbols in `nm -gU`, they only disappear when the member is linked.
    """
    path = write_case(tmp_path, "hello.py", HELLO)
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", SIM, "--skip-check", "-o", str(out))
    assert got.returncode == 0, got.stderr
    dylib = tmp_path / "libhello.dylib"
    linked = subprocess.run(
        [
            "xcrun",
            "-sdk",
            "iphonesimulator",
            "clang",
            "-target",
            "aarch64-apple-ios15.0-simulator",
            "-isysroot",
            _sdk_path("iphonesimulator"),
            "-shared",
            "-o",
            str(dylib),
            "-Wl,-all_load",
            str(out / LIB_NAME),
        ],
        capture_output=True,
        text=True,
    )
    assert linked.returncode == 0, linked.stderr
    nm = subprocess.run(["nm", "-gU", str(dylib)], capture_output=True, text=True)
    assert nm.returncode == 0
    exported = {line.split()[-1].lstrip("_") for line in nm.stdout.splitlines() if line.strip()}
    # The documented surface (issue #2368): the entry pair, the exception
    # introspection quadruple, the typed exports of the fixture's annotated
    # scalars (main, here), and the binding-shim twins ps_bind_init /
    # ps_bind_target_main, which stay visible because the archive reuses
    # the binding shim exactly rather than growing a parallel contract.
    assert exported == {
        "pyscriptc_init",
        "pyscriptc_main",
        "ps_bind_pending",
        "ps_bind_name",
        "ps_bind_message",
        "ps_bind_clear",
        "ps_bind_alloc",
        "ps_bind_free",
        "ps_bind_init",
        "ps_bind_target_main",
        "ps_export_main",
    }


# --- the typed-export widening (issue #2368) ---

EXPORTS = """def add(a: int, b: int) -> int:
    return a + b


def greet(name: str) -> str:
    return "hi " + name


def main() -> None:
    print(str(add(1, 2)))
"""


def test_lib_export_block_renders_prototypes() -> None:
    from pyscriptc.binding import analyze_binding, render_export_prototypes
    from pyscriptc.lower import lower_source

    module = lower_source(EXPORTS, "mod.py")
    emitted, skipped = analyze_binding(module)
    names = [_node_name_emit(fn) for fn in emitted]
    assert "add" in names
    assert "greet" in names
    block = "\n".join(render_export_prototypes(emitted))
    assert "int64_t ps_export_add(int64_t p0, int64_t p1);" in block
    assert "ps_bind_str ps_export_greet(ps_bind_str p0);" in block


def _node_name_emit(fn: dict) -> str:
    from pyscriptc.emit._ir import _node_name

    return _node_name(fn)


def test_header_with_exports_carries_the_contract_block() -> None:
    header = render_header("int64_t ps_export_add(int64_t p0, int64_t p1);", "0.13.0")
    assert "int64_t ps_export_add(int64_t p0, int64_t p1);" in header
    assert "int32_t ps_bind_pending(void);" in header
    assert "void *ps_bind_alloc(size_t len);" in header
    assert "void ps_bind_free(void *ptr);" in header
    assert "} ps_bind_str;" in header
    assert "#define PYSCRIPTC_VERSION_MAJOR 0" in header
    assert '#define PYSCRIPTC_VERSION "0.13.0"' in header
    # prototypes land inside the extern "C" region
    assert header.index("ps_export_add") < header.index("#ifdef __cplusplus\n}")


def test_header_without_exports_stays_minimal() -> None:
    header = render_header()
    assert "ps_export" not in header
    assert "ps_bind_str" not in header
    assert "pyscriptc_main" in header


def test_export_shim_marks_the_surface_default_visible() -> None:
    from pyscriptc.binding import analyze_binding, render_binding_shim
    from pyscriptc.lower import lower_source

    module = lower_source(EXPORTS, "mod.py")
    emitted, _ = analyze_binding(module)
    shim = render_binding_shim("mod", emitted)
    assert "PS_BIND_VIS" in shim
    assert 'visibility("default")' in shim
    assert "PS_BIND_VIS int64_t ps_export_add" in shim or "PS_BIND_VIS" in shim.split("ps_export_add")[0]


def test_exported_build_compiles_the_guard_shim(tmp_path: Path) -> None:
    """The archive of a module with typed exports carries the guard shim object."""
    path = write_case(tmp_path, "hello.py", EXPORTS)
    out = tmp_path / "libout"
    got = compile_cli(
        tmp_path,
        path,
        "--emit",
        "lib",
        "--target",
        ANDROID,
        "--skip-check",
        "-o",
        str(out),
        env={"PYSC_ANDROID_NDK": str(_fake_ndk(tmp_path))},
    )
    assert got.returncode == 0, got.stderr
    members = subprocess.run(["ar", "t", str(out / LIB_NAME)], capture_output=True, text=True)
    names = members.stdout.split()
    assert "hello_export_shim.o" in names
    # the .ll the archive compiled carries the scalar-ABI wrappers
    ll = (out / "hello.ll").read_text(encoding="utf-8")
    assert "ps_bind_target_add" in ll
    # the header declares the export in the seam's ownership contract
    header = (out / HEADER_NAME).read_text(encoding="utf-8")
    assert "int64_t ps_export_add(int64_t p0, int64_t p1);" in header
    assert "ps_bind_str ps_export_greet(ps_bind_str p0);" in header
    assert "PYSCRIPTC_VERSION_MAJOR" in header


def test_exported_scalar_receipt_links_and_runs(tmp_path: Path) -> None:
    """The end-to-end receipt: a C consumer links the archive and calls the
    exported scalar function, init first, correct value back."""
    path = write_case(tmp_path, "hello.py", EXPORTS)
    out = tmp_path / "libout"
    got = compile_cli(
        tmp_path,
        path,
        "--emit",
        "lib",
        "--target",
        ANDROID,
        "--skip-check",
        "-o",
        str(out),
        env=_host_illusion_env(tmp_path),
    )
    assert got.returncode == 0, got.stderr
    consumer_c = tmp_path / "consumer.c"
    consumer_c.write_text(
        "#include <stdio.h>\n"
        '#include "pyscriptc.h"\n'
        "int main(void) {\n"
        "    pyscriptc_init();\n"
        '    printf("%lld\\n", (long long)ps_export_add(20, 22));\n'
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    consumer = tmp_path / "consumer"
    linked = subprocess.run(
        ["cc", str(consumer_c), "-I", str(out), str(out / LIB_NAME), "-lm", "-lpthread", "-o", str(consumer)],
        capture_output=True,
        text=True,
    )
    assert linked.returncode == 0, linked.stderr
    ran = subprocess.run([str(consumer)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "42\n"


def test_island_exports_filter_splits_the_planes() -> None:
    """The filter the archive build applies: island-routed functions drop with
    their reason, native ones survive; a module-top-level violation drops
    nothing (the archive carries the island runtime)."""
    from pyscriptc.binding import analyze_binding, filter_island_exports
    from pyscriptc.lower import lower_source

    module = lower_source(EXPORTS, "mod.py")
    emitted, _ = analyze_binding(module)
    plane_map = {
        "moduleTopLevel": "native",
        "functions": {"add": "native", "greet": "island"},
        "demotedBy": {"greet": "calls eval"},
    }
    kept, dropped = filter_island_exports(emitted, plane_map)
    kept_names = [_node_name_emit(fn) for fn in kept]
    assert "add" in kept_names
    assert "greet" not in kept_names
    assert dropped == [("greet", "calls eval")]

    top_only = {
        "moduleTopLevel": "island",
        "functions": {"add": "native"},
        "demotedBy": {"<module>": "the module body routes to the island"},
    }
    kept, dropped = filter_island_exports(emitted, top_only)
    assert len(kept) == len(emitted)
    assert dropped == []

    # empty plane map: nothing drops
    kept, dropped = filter_island_exports(emitted, None)
    assert len(kept) == len(emitted)
    assert dropped == []


# --- the desktop archive build (issue #2368) ---


def test_desktop_fake_build_excludes_the_island_and_compiles_hidden(
    tmp_path: Path, fake_cc: Path, isolated_rt_cache: Path
) -> None:
    """The desktop shape: no exclusions beyond the island, positional ar."""
    chain = MobileToolchain(
        cc=("fakecc",),
        target_flags=(),
        archive=("ar", "rcs"),
        archive_output_style="positional",
    )
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "llvm", "--skip-check")
    assert got.returncode == 0, got.stderr
    ll = tmp_path / "hello.ll"

    out = tmp_path / "libout"
    artifacts = build_library(ll, out, None, desktop=True, toolchain=chain, use_cache=False)
    assert artifacts["archive"].is_file()
    members = subprocess.run(["ar", "t", str(artifacts["archive"])], capture_output=True, text=True)
    names = members.stdout.split()
    assert "hello.o" in names
    assert "ps_island.o" not in names
    # the desktop archive carries the surfaces mobile excludes
    assert "ps_sub.o" in names
    compiles = [argv for argv in _log_calls(fake_cc) if "-c" in argv]
    for argv in compiles:
        assert "-fvisibility=hidden" in argv
        # no cross target on a host build
        assert "-target" not in argv


def test_desktop_island_build_adds_the_python_include(tmp_path: Path, fake_cc: Path, isolated_rt_cache: Path) -> None:
    """An island-carrying archive compiles ps_island.c against the host headers."""
    import sysconfig

    chain = MobileToolchain(
        cc=("fakecc",),
        target_flags=(),
        archive=("ar", "rcs"),
        archive_output_style="positional",
    )
    path = write_case(tmp_path, "hello.py", HELLO)
    got = compile_cli(tmp_path, path, "--emit", "llvm", "--skip-check")
    assert got.returncode == 0, got.stderr
    ll = tmp_path / "hello.ll"

    artifacts = build_library(
        ll, tmp_path / "libout", None, desktop=True, include_island=True, toolchain=chain, use_cache=False
    )
    members = subprocess.run(["ar", "t", str(artifacts["archive"])], capture_output=True, text=True)
    assert "ps_island.o" in members.stdout.split()
    include = sysconfig.get_path("include")
    island_compile = None
    for argv in _log_calls(fake_cc):
        if "-c" in argv and any("ps_island.c" in arg for arg in argv):
            island_compile = argv
    assert island_compile is not None
    assert include in island_compile


needs_zig_and_cc = pytest.mark.skipif(
    shutil.which("zig") is None or shutil.which("cc") is None,
    reason="needs zig and a host cc for the consumer link",
)


@needs_zig_and_cc
def test_desktop_host_archive_links_and_runs_a_consumer(tmp_path: Path, isolated_rt_cache: Path) -> None:
    """The end-to-end receipt: compile to the archive, link a C consumer, run it."""
    path = write_case(tmp_path, "hello.py", HELLO)
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--skip-check", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert (out / LIB_NAME).is_file()
    assert (out / HEADER_NAME).is_file()

    consumer_c = tmp_path / "consumer.c"
    consumer_c.write_text(
        '#include "pyscriptc.h"\nint main(void) { return pyscriptc_main(); }\n',
        encoding="utf-8",
    )
    consumer = tmp_path / "consumer"
    linked = subprocess.run(
        [
            "cc",
            str(consumer_c),
            "-I",
            str(out),
            str(out / LIB_NAME),
            "-lm",
            "-lpthread",
            "-o",
            str(consumer),
        ],
        capture_output=True,
        text=True,
    )
    assert linked.returncode == 0, linked.stderr
    ran = subprocess.run([str(consumer)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "2\n"


@needs_zig_and_cc
def test_desktop_cross_target_archive_builds(tmp_path: Path, isolated_rt_cache: Path) -> None:
    """A desktop cross triple is a zig `-target` away, same as the binary lane."""
    path = write_case(tmp_path, "hello.py", HELLO)
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", DESKTOP, "--skip-check", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert (out / LIB_NAME).is_file()


def _wasmtime() -> str | None:
    return os.environ.get("PYSC_WASMTIME") or shutil.which("wasmtime")


def _uleb(blob: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        byte = blob[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte & 0x80 == 0:
            return value, pos
        shift += 7


def _wasm_name(blob: bytes, pos: int) -> tuple[str, int]:
    size, pos = _uleb(blob, pos)
    return blob[pos : pos + size].decode("utf-8"), pos + size


def _skip_wasm_limits(blob: bytes, pos: int) -> int:
    flags, pos = _uleb(blob, pos)
    _, pos = _uleb(blob, pos)
    if flags & 1:
        _, pos = _uleb(blob, pos)
    return pos


def _wasm_custom_section_names(blob: bytes) -> list[str]:
    assert blob[:4] == b"\0asm"
    names: list[str] = []
    pos = 8
    while pos < len(blob):
        section = blob[pos]
        pos += 1
        size, pos = _uleb(blob, pos)
        end = pos + size
        if section == 0:
            name_len, at = _uleb(blob, pos)
            names.append(blob[at : at + name_len].decode("utf-8"))
        pos = end
    return names


def _wasm_export_signatures(blob: bytes) -> dict[str, tuple[list[int], list[int]]]:
    """The exported function signatures of a core wasm module.

    The browser ABI is the raw numeric signature, so the receipt cannot stop
    at "the symbol exists": JS passes BigInt exactly when a parameter or
    result is i64.
    """
    assert blob[:4] == b"\0asm"
    types: list[tuple[list[int], list[int]]] = []
    functions: list[int] = []
    imported_functions = 0
    exported: list[tuple[str, int, int]] = []
    pos = 8
    while pos < len(blob):
        section = blob[pos]
        pos += 1
        size, pos = _uleb(blob, pos)
        end = pos + size
        if section == 1:
            count, at = _uleb(blob, pos)
            for _ in range(count):
                assert blob[at] == 0x60
                at += 1
                param_count, at = _uleb(blob, at)
                params = list(blob[at : at + param_count])
                at += param_count
                result_count, at = _uleb(blob, at)
                results = list(blob[at : at + result_count])
                at += result_count
                types.append((params, results))
        elif section == 2:
            count, at = _uleb(blob, pos)
            for _ in range(count):
                _, at = _wasm_name(blob, at)
                _, at = _wasm_name(blob, at)
                kind = blob[at]
                at += 1
                if kind == 0:
                    _, at = _uleb(blob, at)
                    imported_functions += 1
                elif kind == 1:
                    at += 1
                    at = _skip_wasm_limits(blob, at)
                elif kind == 2:
                    at = _skip_wasm_limits(blob, at)
                elif kind == 3:
                    at += 2
                else:
                    raise AssertionError(f"unknown wasm import kind {kind}")
        elif section == 3:
            count, at = _uleb(blob, pos)
            for _ in range(count):
                type_index, at = _uleb(blob, at)
                functions.append(type_index)
        elif section == 7:
            count, at = _uleb(blob, pos)
            for _ in range(count):
                name, at = _wasm_name(blob, at)
                kind = blob[at]
                at += 1
                index, at = _uleb(blob, at)
                exported.append((name, kind, index))
        pos = end
    out: dict[str, tuple[list[int], list[int]]] = {}
    for name, kind, index in exported:
        if kind == 0 and index >= imported_functions:
            out[name] = types[functions[index - imported_functions]]
    return out


@pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")
@pytest.mark.skipif(_wasmtime() is None, reason="wasmtime not on PATH (set PYSC_WASMTIME)")
def test_wasm_library_builds_a_browser_reactor(tmp_path: Path, isolated_rt_cache: Path) -> None:
    """The web receipt: the archive omits process/runtime sources and links a callable reactor."""
    path = write_case(tmp_path, "demo.py", "def add(a: int, b: int) -> int:\n    return a + b\n")
    out = tmp_path / "lib"
    got = compile_cli(tmp_path, path, "--emit", "lib", "--target", "wasm32-wasi-musl", "--skip-check", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert (out / LIB_NAME).is_file()
    reactor = out / "libpyscriptc.wasm"
    assert reactor.is_file()
    blob = reactor.read_bytes()
    assert b"ps_bind_alloc" in blob
    assert not [name for name in _wasm_custom_section_names(blob) if name.startswith(".debug_")]
    assert "void *ps_bind_alloc(size_t len);" in (out / HEADER_NAME).read_text(encoding="utf-8")
    signatures = _wasm_export_signatures(blob)
    i32 = 0x7F
    i64 = 0x7E
    assert signatures["ps_bind_alloc"] == ([i32], [i32])
    assert signatures["ps_bind_free"] == ([i32], [])
    assert signatures["ps_export_add"] == ([i64, i64], [i64])

    ran = subprocess.run(
        [_wasmtime() or "wasmtime", "run", "--invoke", "ps_export_add", str(reactor), "20", "22"],
        capture_output=True,
        text=True,
    )
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.strip().splitlines()[-1] == "42"
