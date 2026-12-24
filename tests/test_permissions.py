"""The compile-time permission policy (issue #1686 layer 1).

`--allow-read`/`--allow-write`/`--allow-net`/`--deny-exec` bake a manifest
into the artifact; the runtime enforces it at the IO intrinsics and raises
PermissionError outside policy. A compile with no flags produces the link
shape it always did, and enforcement is per-dimension opt-in.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc.llvm import link_binary

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        timeout=240,
    )


def _ll(tmp_path: Path) -> Path:
    ll = tmp_path / "m.ll"
    ll.write_text("define i32 @main() {\n  ret i32 0\n}\n", encoding="utf-8")
    return ll


# --- the link shape -------------------------------------------------------


def test_no_policy_writes_no_generated_unit(tmp_path: Path, monkeypatch) -> None:
    """A flag-free compile keeps the link line it always had: the manifest
    unit is never written, so nothing about the feature reaches the artifact."""
    monkeypatch.setenv("PYSC_NO_RT_CACHE", "1")
    record: list[list[str]] = []
    link_binary(_ll(tmp_path), tmp_path / "a", record=record)
    compiles = [cmd for cmd in record if "-c" in cmd]
    assert not any("psperm" in " ".join(cmd) for cmd in compiles)
    assert not (tmp_path / "a.psperm.gen.c").exists()


def test_a_policy_compiles_a_generated_unit_into_the_link(tmp_path: Path, monkeypatch) -> None:
    """The manifest rides a generated C unit through the per-unit loop."""
    monkeypatch.setenv("PYSC_NO_RT_CACHE", "1")
    record: list[list[str]] = []
    link_binary(_ll(tmp_path), tmp_path / "a", record=record, perm_manifest="read=/tmp\nexec=deny\n")
    gen = tmp_path / "a.psperm.gen.c"
    assert gen.exists()
    text = gen.read_text(encoding="utf-8")
    assert "ps_perm_manifest_blob" in text
    compiles = [cmd for cmd in record if "-c" in cmd]
    assert any(str(gen) in cmd for cmd in compiles), compiles


# --- end to end -----------------------------------------------------------

PROBE = """import sys
import subprocess

mode = sys.argv[1] if len(sys.argv) > 1 else ""
if mode == "read-ok":
    f = open("ALLOWED/data.txt", "r")
    print("READ OK:", f.read().strip())
    f.close()
elif mode == "read-denied":
    f = open("/etc/hostname", "r")
    print("READ LEAKED")
    f.close()
elif mode == "write-ok":
    f = open("ALLOWED/out.txt", "w")
    f.write("written")
    f.close()
    print("WRITE OK")
elif mode == "write-denied":
    f = open("DENIED/out.txt", "w")
    print("WRITE LEAKED")
    f.close()
elif mode == "exec":
    r = subprocess.run(["echo", "hi"], capture_output=True)
    print("EXEC HAPPENED")
elif mode == "net":
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.connect(("127.0.0.1", 1))
    print("CONNECT LEAKED")
elif mode == "copy-denied-src":
    import shutil
    shutil.copyfile("/etc/hostname", "ALLOWED/copy.txt")
    print("COPY LEAKED")
elif mode == "copy-denied-dst":
    import shutil
    shutil.copyfile("ALLOWED/data.txt", "DENIED/copy.txt")
    print("COPY LEAKED")
elif mode == "copy-ok":
    import shutil
    shutil.copyfile("ALLOWED/data.txt", "ALLOWED/copy.txt")
    print("COPY OK")
elif mode == "mkdir-denied":
    import os
    os.mkdir("DENIED/newdir")
    print("MKDIR LEAKED")
elif mode == "pathwrite-denied":
    from pathlib import Path
    Path("DENIED/p.txt").write_text("x")
    print("PATHWRITE LEAKED")
print("done", mode)
"""


def _compile_probe(tmp_path: Path, source: Path, name: str, *flags: str) -> Path:
    binary = tmp_path / name
    comp = _run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--strict",
        "--emit",
        "bin",
        "-o",
        str(binary),
        "--embed-python",
        "host",
        *flags,
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    return binary


@pytest.fixture(scope="module")
def probe_setup(tmp_path_factory):
    """One compile carries every flag; the cases share it."""
    tmp_path = tmp_path_factory.mktemp("permprobe")
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "data.txt").write_text("hello-data", encoding="utf-8")
    denied = tmp_path / "denied"
    denied.mkdir()
    source = tmp_path / "probe.py"
    source.write_text(PROBE.replace("ALLOWED", str(allowed)).replace("DENIED", str(denied)), encoding="utf-8")
    enforced = _compile_probe(
        tmp_path,
        source,
        "probe_enforced",
        "--allow-read",
        str(allowed),
        "--allow-write",
        str(allowed),
        "--allow-net",
        "example.com:443",
        "--deny-exec",
    )
    free = _compile_probe(tmp_path, source, "probe_free")
    return tmp_path, enforced, free


def _run(binary: Path, mode: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(binary), mode], capture_output=True, text=True, timeout=60, cwd=cwd)


def test_allowed_read_and_write_pass(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, _free = probe_setup
    run = _run(enforced, "read-ok", setup_tmp)
    assert "READ OK: hello-data" in run.stdout, run.stderr
    run = _run(enforced, "write-ok", setup_tmp)
    assert "WRITE OK" in run.stdout, run.stderr


def test_denied_read_raises_permission_error(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, _free = probe_setup
    run = _run(enforced, "read-denied", setup_tmp)
    assert "READ LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    assert "/etc/hostname" in run.stderr
    assert run.returncode != 0


def test_denied_write_raises_and_never_creates(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, _free = probe_setup
    run = _run(enforced, "write-denied", setup_tmp)
    assert "WRITE LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    assert not (setup_tmp / "denied" / "out.txt").exists()


def test_deny_exec_refuses_the_spawn(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, free = probe_setup
    run = _run(enforced, "exec", setup_tmp)
    assert "EXEC HAPPENED" not in run.stdout
    assert "PermissionError" in run.stderr
    # the control artifact (no flags) spawns freely: enforcement is opt-in
    run = _run(free, "exec", setup_tmp)
    assert "EXEC HAPPENED" in run.stdout, run.stderr


def test_net_outside_the_allowlist_raises(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, free = probe_setup
    run = _run(enforced, "net", setup_tmp)
    assert "CONNECT LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    # enforcement is per-dimension: the control has no net rules and connects
    # (the refusal here is the connect itself failing - port 1 is closed -
    # which must not be a PermissionError)
    run = _run(free, "net", setup_tmp)
    assert "PermissionError" not in run.stderr


def test_shutil_copy_enforced_on_both_ends(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, _free = probe_setup
    run = _run(enforced, "copy-ok", setup_tmp)
    assert "COPY OK" in run.stdout, run.stderr
    run = _run(enforced, "copy-denied-src", setup_tmp)
    assert "COPY LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    run = _run(enforced, "copy-denied-dst", setup_tmp)
    assert "COPY LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    assert not (setup_tmp / "denied" / "copy.txt").exists()


def test_mkdir_and_pathlib_write_enforced(tmp_path, probe_setup) -> None:
    setup_tmp, enforced, _free = probe_setup
    run = _run(enforced, "mkdir-denied", setup_tmp)
    assert "MKDIR LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    assert not (setup_tmp / "denied" / "newdir").exists()
    run = _run(enforced, "pathwrite-denied", setup_tmp)
    assert "PATHWRITE LEAKED" not in run.stdout
    assert "PermissionError" in run.stderr
    assert not (setup_tmp / "denied" / "p.txt").exists()


def test_the_manifest_is_inspectable_in_the_artifact(tmp_path, probe_setup) -> None:
    """The attestation property: the rules are readable out of the binary
    without running it, so a wrapper can inspect policy before invocation."""
    setup_tmp, enforced, _free = probe_setup
    blob = enforced.read_bytes()
    assert b"exec=deny\n" in blob
    assert b"net=example.com:443\n" in blob


def test_newline_in_a_rule_refuses_the_compile(tmp_path) -> None:
    """A newline in a flag value would smuggle extra manifest lines."""
    source = tmp_path / "ok.py"
    source.write_text("print('x')\n", encoding="utf-8")
    comp = _run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "ok"),
        "--allow-read",
        "/tmp\nexec=deny",
        cwd=tmp_path,
    )
    assert comp.returncode != 0
    assert "single lines" in comp.stderr


def test_island_content_surfaces_the_partial_enforcement_note(tmp_path) -> None:
    """The chokepoint covers the runtime intrinsics only; island-routed IO
    runs inside embedded CPython unmediated, and the compile must say so."""
    source = tmp_path / "mixed.py"
    source.write_text("def f(x: int):\n    return eval('x + 1')\nprint(f(41))\n", encoding="utf-8")
    comp = _run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--emit",
        "bin",
        "-o",
        str(tmp_path / "mixed"),
        "--embed-python",
        "host",
        # the suite pins PYSC_STRICT=1 session-wide; island admission needs
        # the always-compiles posture back
        "--no-strict",
        "--deny-exec",
        cwd=tmp_path,
    )
    assert comp.returncode == 0, comp.stderr
    assert "partially enforced" in comp.stderr or "native plane only" in comp.stderr
