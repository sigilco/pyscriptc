"""Artifact provenance rows for backend capability bindings."""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest
from tests.test_gates import run_cli, write_case

from pyscriptc.backend_provenance import backend_provenance
from pyscriptc.ffi_manifest import load_manifest


def test_backend_provenance_hashes_manifest_inputs_and_link_flags(tmp_path: Path) -> None:
    (tmp_path / "impl.c").write_text("int impl(void) { return 1; }\n", encoding="utf-8")
    (tmp_path / "prebuilt.o").write_bytes(b"object")
    (tmp_path / "included.h").write_text("#define DEMO 1\n", encoding="utf-8")
    manifest_path = tmp_path / "ffi.toml"
    manifest_path.write_text(
        """
[manifest]
module = "demo_backend"
ps_abi = 1
format = 1
libs = ["curl"]
lib_dirs = ["vendor/lib"]
include_dirs = ["vendor/include"]
frameworks = ["Accelerate"]
framework_dirs = ["vendor/frameworks"]
msvc_libs = ["sqlite3"]

[backend]
name = "demo"
capability = "net.http"
version = "1.0"
abi = 0

[[source]]
path = "impl.c"
depends = ["included.h"]

[[source]]
objects = ["prebuilt.o"]
""".lstrip(),
        encoding="utf-8",
    )

    rows = backend_provenance([load_manifest(manifest_path)])

    assert len(rows) == 1
    row = rows[0]
    assert row["name"] == "demo"
    assert row["capability"] == "net.http"
    assert row["backendAbi"] == 0
    assert row["manifest"] == "ffi.toml"
    assert row["manifestSha256"] == hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert row["libs"] == ["curl"]
    assert row["libDirs"] == ["vendor/lib"]
    assert row["includeDirs"] == ["vendor/include"]
    assert row["frameworks"] == ["Accelerate"]
    assert row["frameworkDirs"] == ["vendor/frameworks"]
    assert row["msvcLibs"] == ["sqlite3"]
    assert row["trust"] == "pinned-manifest-sha256"
    assert row["dynamicDependencies"] == [
        {"name": "curl", "source": "libs"},
        {"name": "Accelerate", "source": "frameworks"},
        {"name": "sqlite3.lib", "source": "msvc_libs"},
    ]
    assert [(item["path"], item["kind"]) for item in row["inputs"]] == [
        ("impl.c", "source"),
        ("included.h", "dependency"),
        ("prebuilt.o", "object"),
    ]
    assert row["inputs"][0]["sha256"] == hashlib.sha256((tmp_path / "impl.c").read_bytes()).hexdigest()
    assert row["inputs"][2]["sha256"] == hashlib.sha256((tmp_path / "prebuilt.o").read_bytes()).hexdigest()


def test_backend_provenance_sorts_rows_by_capability(tmp_path: Path) -> None:
    manifests = []
    for capability in ("z.last", "a.first"):
        source = tmp_path / f"{capability}.c"
        source.write_text("int x;\n", encoding="utf-8")
        path = tmp_path / f"{capability}.toml"
        path.write_text(
            f'''
[manifest]
module = "mod_{capability.replace(".", "_")}"
ps_abi = 1
format = 1

[backend]
name = "{capability}"
capability = "{capability}"
version = "1"
abi = 0

[[source]]
path = "{source.name}"
'''.lstrip(),
            encoding="utf-8",
        )
        manifests.append(load_manifest(path))

    rows = backend_provenance(manifests)
    assert [row["capability"] for row in rows] == ["a.first", "z.last"]


@pytest.mark.skipif(shutil.which("clang") is None, reason="clang required")
def test_compile_report_carries_backend_provenance(tmp_path: Path) -> None:
    (tmp_path / "impl.c").write_text("int demo_backend_impl(void) { return 1; }\n", encoding="utf-8")
    manifest_path = tmp_path / "ffi.toml"
    manifest_path.write_text(
        """
[manifest]
module = "demo_backend"
ps_abi = 1
format = 1

[backend]
name = "demo"
capability = "net.http"
version = "1.0"
abi = 0

[[source]]
path = "impl.c"
""".lstrip(),
        encoding="utf-8",
    )
    source = write_case(tmp_path, "program.py", "print('ok')\n")
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\nversion = "0.1.0"\n\n[tool.pyscriptc]\ntrusted-backends = ["net.http={digest}"]\n',
        encoding="utf-8",
    )

    got = run_cli("compile", str(source), "--skip-check", "--ffi", str(manifest_path))

    assert got.returncode == 0, got.stderr
    report = json.loads((tmp_path / "program.report.json").read_text(encoding="utf-8"))
    rows = report["backendBindings"]
    assert len(rows) == 1
    assert rows[0]["capability"] == "net.http"
    assert rows[0]["inputs"][0]["path"] == "impl.c"
    assert rows[0]["manifestSha256"] == hashlib.sha256(manifest_path.read_bytes()).hexdigest()


def test_backend_provenance_uses_target_selected_link_inputs(tmp_path: Path) -> None:
    (tmp_path / "impl.c").write_text("int impl(void) { return 1; }\n", encoding="utf-8")
    manifest_path = tmp_path / "ffi.toml"
    manifest_path.write_text(
        """
[manifest]
module = "demo_backend"
ps_abi = 1
format = 1
libs = ["curl"]

[link.linux]
libs = ["ssl"]
lib_dirs = ["linux/lib"]

[link.x86_64-linux-gnu]
libs = ["z"]

[backend]
name = "demo"
capability = "net.http"
version = "1.0"
abi = 0

[[source]]
path = "impl.c"
""".lstrip(),
        encoding="utf-8",
    )

    rows = backend_provenance([load_manifest(manifest_path)], target="x86_64-linux-gnu")

    assert rows[0]["libs"] == ["z"]
    assert rows[0]["libDirs"] == ["linux/lib"]
    assert rows[0]["dynamicDependencies"] == [{"name": "z", "source": "libs"}]


def test_compile_report_carries_target_selected_backend_inputs(tmp_path: Path) -> None:
    (tmp_path / "impl.c").write_text("int demo_backend_impl(void) { return 1; }\n", encoding="utf-8")
    manifest_path = tmp_path / "ffi.toml"
    if sys.platform == "darwin":
        selector = "macos"
    elif sys.platform in {"win32", "cygwin"}:
        selector = "windows"
    else:
        selector = "linux"
    manifest_path.write_text(
        f"""
[manifest]
module = "demo_backend"
ps_abi = 1
format = 1

[link.{selector}]
lib_dirs = ["target-vendor/lib"]

[backend]
name = "demo"
capability = "net.http"
version = "1.0"
abi = 0

[[source]]
path = "impl.c"
""".lstrip(),
        encoding="utf-8",
    )
    source = write_case(tmp_path, "program.py", "print('ok')\n")
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\nversion = "0.1.0"\n\n[tool.pyscriptc]\ntrusted-backends = ["net.http={digest}"]\n',
        encoding="utf-8",
    )

    got = run_cli("compile", str(source), "--skip-check", "--ffi", str(manifest_path))

    assert got.returncode == 0, got.stderr
    report = json.loads((tmp_path / "program.report.json").read_text(encoding="utf-8"))
    assert report["backendBindings"][0]["libDirs"] == ["target-vendor/lib"]


def manifest_for_trust_test(tmp_path: Path) -> Path:
    (tmp_path / "impl.c").write_text("int demo_backend_impl(void) { return 1; }\n", encoding="utf-8")
    path = tmp_path / "ffi.toml"
    path.write_text(
        """
[manifest]
module = "demo_backend"
ps_abi = 1
format = 1

[backend]
name = "demo"
capability = "net.http"
version = "1.0"
abi = 0

[[source]]
path = "impl.c"
""".lstrip(),
        encoding="utf-8",
    )
    return path


@pytest.mark.skipif(shutil.which("clang") is None, reason="clang required")
def test_custom_backend_requires_an_explicit_manifest_pin(tmp_path: Path) -> None:
    manifest_path = manifest_for_trust_test(tmp_path)
    source = write_case(tmp_path, "program.py", "print('ok')\n")

    got = run_cli("compile", str(source), "--skip-check", "--ffi", str(manifest_path))

    assert got.returncode == 1
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert f'trusted-backends = ["net.http={digest}"]' in got.stderr
    assert "PS4018" in got.stderr


@pytest.mark.skipif(shutil.which("clang") is None, reason="clang required")
def test_a_wrong_custom_backend_pin_is_refused(tmp_path: Path) -> None:
    manifest_path = manifest_for_trust_test(tmp_path)
    source = write_case(tmp_path, "program.py", "print('ok')\n")
    wrong = "0" * 64
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\nversion = "0.1.0"\n\n[tool.pyscriptc]\ntrusted-backends = ["net.http={wrong}"]\n',
        encoding="utf-8",
    )

    got = run_cli("compile", str(source), "--skip-check", "--ffi", str(manifest_path))

    assert got.returncode == 1
    assert "PS4018" in got.stderr


@pytest.mark.skipif(shutil.which("clang") is None, reason="clang required")
def test_a_trusted_custom_backend_compiles_and_runs(tmp_path: Path) -> None:
    (tmp_path / "impl.c").write_text("long demo_add1(long x) { return x + 1; }\n", encoding="utf-8")
    manifest_path = tmp_path / "ffi.toml"
    manifest_path.write_text(
        """
[manifest]
module = "demo_backend"
ps_abi = 1
format = 1

[backend]
name = "demo"
capability = "demo.math"
version = "1.0"
abi = 0

[[source]]
path = "impl.c"

[[fn]]
name = "add1"
py = "(x: int) -> int"
c_symbol = "demo_add1"
abi = "demo_add1"
""".lstrip(),
        encoding="utf-8",
    )
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "demo"\nversion = "0.1.0"\n\n[tool.pyscriptc]\ntrusted-backends = ["demo.math={digest}"]\n',
        encoding="utf-8",
    )
    source = write_case(
        tmp_path,
        "program.py",
        "import demo_backend\n\n\ndef answer() -> int:\n    return demo_backend.add1(41)\n",
    )

    got = run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--run",
        "--call",
        "answer",
        "--ffi",
        str(manifest_path),
        "-o",
        str(tmp_path / "program"),
    )

    assert got.returncode == 0, got.stderr
    assert got.stdout == "42\n"
