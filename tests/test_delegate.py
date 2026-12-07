# SPDX-License-Identifier: Apache-2.0
"""Foreign delegate target descriptors and handoff execution (issue #1477)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import run_cli, write_case

from pyscriptc.delegate import instrument_source, load_delegate, parse_kernel

needs_clang = pytest.mark.skipif(shutil.which("clang") is None, reason="clang required")


def write_copy_delegate(tmp_path: Path) -> Path:
    descriptor = tmp_path / "copydelegate.toml"
    descriptor.write_text(
        f'''
[delegate]
schema = 1
name = "copydelegate"
kind = "compile"

[compile]
argv = ["{shutil.which("cp")}", "{{handoff}}", "{{artifact}}"]
artifact_suffix = ".out"

[run]
argv = ["{sys.executable}", "{{artifact}}"]
pass_argv = true
'''.lstrip(),
        encoding="utf-8",
    )
    return descriptor


def test_builtin_delegate_descriptors_validate() -> None:
    assert load_delegate("codon").kind == "compile"
    assert load_delegate("micropython").artifact_suffix == ".mpy"
    assert load_delegate("mojo").kind == "binding"


def test_kernel_marker_shapes_validate() -> None:
    function = parse_kernel("total=jit")
    loop = parse_kernel("total.loop=par(num_threads=2)")
    assert (function.name, function.loop, function.decorator) == ("total", False, "jit")
    assert (loop.name, loop.loop, loop.decorator) == ("total", True, "par(num_threads=2)")


def test_kernel_markers_inject_into_the_handoff_copy_only(tmp_path: Path) -> None:
    source = write_case(
        tmp_path,
        "kernel.py",
        "def total() -> None:\n"
        "    total = 0\n"
        "    for i in range(3):\n"
        "        total += i\n"
        "    print(total)\n\n"
        "total()\n",
    )
    handoff = instrument_source(source, ["total=jit", "total.loop=par"], tmp_path / "handoff")

    original = source.read_text(encoding="utf-8")
    instrumented = handoff.read_text(encoding="utf-8")
    assert "@jit" not in original
    assert "@par" not in original
    assert instrumented.index("@jit") < instrumented.index("def total")
    assert instrumented.index("@par") < instrumented.index("for i in range")
    assert instrumented.count("@par") == 1


def test_an_invalid_kernel_marker_is_refused(tmp_path: Path) -> None:
    source = write_case(tmp_path, "kernel.py", "def total() -> None:\n    pass\n")
    descriptor = write_copy_delegate(tmp_path)

    got = run_cli("run", str(source), "--skip-check", "--delegate", str(descriptor), "--kernel", "missing=jit")

    assert got.returncode == 1
    assert "PS4308" in got.stderr
    assert "missing" in got.stderr


def test_delegate_compile_and_run_use_the_foreign_toolchain(tmp_path: Path) -> None:
    descriptor = write_copy_delegate(tmp_path)
    source = write_case(tmp_path, "app.py", "import sys\nprint('delegated', sys.argv[1])\n")
    artifact = tmp_path / "app.out"

    compiled = run_cli("compile", str(source), "--skip-check", "--delegate", str(descriptor), "-o", str(artifact))

    assert compiled.returncode == 0, compiled.stderr
    assert artifact.is_file()

    ran = run_cli("run", str(source), "--skip-check", "--delegate", str(descriptor), "--", "ok")

    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "delegated ok\n"


def test_delegate_compile_run_prints_the_artifact_before_streaming_output(tmp_path: Path) -> None:
    descriptor = write_copy_delegate(tmp_path)
    source = write_case(tmp_path, "app.py", "import sys\nprint('delegated', sys.argv[1])\n")
    artifact = tmp_path / "app.out"

    got = run_cli(
        "compile",
        str(source),
        "--skip-check",
        "--delegate",
        str(descriptor),
        "-o",
        str(artifact),
        "--run",
        "--",
        "ok",
    )

    assert got.returncode == 0, got.stderr
    assert got.stdout == f"{artifact}\ndelegated ok\n"


def test_delegate_compile_refuses_python_source_artifact_collisions(tmp_path: Path) -> None:
    descriptor = write_copy_delegate(tmp_path)
    source = write_case(tmp_path, "app.py", "print('x')\n")

    got = run_cli(
        "compile", str(source), "--skip-check", "--delegate", str(descriptor), "-o", str(tmp_path / "copy.py")
    )

    assert got.returncode == 1
    assert "PS4309" in got.stderr
    assert "non-.py output" in got.stderr


def test_a_missing_delegate_tool_is_a_named_refusal(tmp_path: Path) -> None:
    descriptor = tmp_path / "missing.toml"
    descriptor.write_text(
        """
[delegate]
schema = 1
name = "missing"
kind = "compile"

[compile]
argv = ["pyscriptc-tool-that-does-not-exist", "{handoff}"]
artifact_suffix = ".out"

[run]
argv = ["{artifact}"]
""".lstrip(),
        encoding="utf-8",
    )
    source = write_case(tmp_path, "app.py", "print('x')\n")

    got = run_cli(
        "compile", str(source), "--skip-check", "--delegate", str(descriptor), "-o", str(tmp_path / "app.out")
    )

    assert got.returncode == 1
    assert "PS4307" in got.stderr
    assert "not on PATH" in got.stderr


def test_delegate_rejects_repeated_kernel_functions(tmp_path: Path) -> None:
    descriptor = write_copy_delegate(tmp_path)
    source = write_case(tmp_path, "app.py", "def total() -> None:\n    pass\n")

    got = run_cli(
        "run",
        str(source),
        "--skip-check",
        "--delegate",
        str(descriptor),
        "--kernel",
        "total=one",
        "--kernel",
        "total=two",
    )

    assert got.returncode == 1
    assert "PS4308" in got.stderr
    assert "distinct functions" in got.stderr


def test_delegate_descriptors_refuse_unknown_keys(tmp_path: Path) -> None:
    descriptor = tmp_path / "unknown.toml"
    descriptor.write_text(
        """
[delegate]
schema = 1
name = "unknown"
kind = "compile"

[compile]
argv = ["cp", "{handoff}", "{artifact}"]
unexpected = true

[run]
argv = ["{artifact}"]
""".lstrip(),
        encoding="utf-8",
    )
    source = write_case(tmp_path, "app.py", "print('x')\n")

    got = run_cli("run", str(source), "--skip-check", "--delegate", str(descriptor))

    assert got.returncode == 1
    assert "PS4306" in got.stderr
    assert "unknown [compile] key" in got.stderr


def test_delegate_compile_enforces_the_declared_artifact_suffix(tmp_path: Path) -> None:
    descriptor = tmp_path / "mpyshaped.toml"
    descriptor.write_text(
        """
[delegate]
schema = 1
name = "mpyshaped"
kind = "compile"

[compile]
argv = ["/usr/bin/cp", "{handoff}", "{artifact}"]
artifact_suffix = ".mpy"

[run]
argv = ["/home/ubuntu/.pyenv/versions/3.12.16/bin/python3", "{artifact}"]
""".lstrip(),
        encoding="utf-8",
    )
    source = write_case(tmp_path, "app.py", "print('x')\n")

    got = run_cli(
        "compile", str(source), "--skip-check", "--delegate", str(descriptor), "-o", str(tmp_path / "app.out")
    )

    assert got.returncode == 1
    assert "PS4309" in got.stderr
    assert "declared .mpy suffix" in got.stderr


def test_builtin_delegate_names_do_not_escape_the_package(tmp_path: Path) -> None:
    source = write_case(tmp_path, "app.py", "print('x')\n")

    got = run_cli("run", str(source), "--skip-check", "--delegate", "../codon")

    assert got.returncode == 1
    assert "PS4306" in got.stderr
    assert "unknown delegate" in got.stderr


def test_codon_scalar_probe_byte_compares_cpython_when_installed(tmp_path: Path) -> None:
    if shutil.which("codon") is None:
        pytest.skip("codon is not installed")
    source = Path("probes/delegates/scalar.py").resolve()

    oracle = run_cli("run", str(source), "--skip-check")
    delegated = run_cli("run", str(source), "--skip-check", "--delegate", "codon")

    assert oracle.returncode == 0
    assert delegated.returncode == 0, delegated.stderr
    assert delegated.stdout == oracle.stdout == "delegate-scalar 42 45 21\n"


def test_codon_loop_kernel_compiles_and_runs_when_installed(tmp_path: Path) -> None:
    if shutil.which("codon") is None:
        pytest.skip("codon is not installed")
    source = write_case(
        tmp_path,
        "app.py",
        "def total() -> int:\n"
        "    out = 0\n"
        "    for i in range(4):\n"
        "        out += i\n"
        "    return out\n"
        "\n"
        "print('par', total())\n",
    )

    delegated = run_cli("run", str(source), "--skip-check", "--delegate", "codon", "--kernel", "total.loop=par")

    assert delegated.returncode == 0, delegated.stderr
    assert delegated.stdout == "par 6\n"


def test_micropython_scalar_probe_byte_compares_cpython_when_installed(tmp_path: Path) -> None:
    if shutil.which("mpy-cross") is None or shutil.which("micropython") is None:
        pytest.skip("micropython and mpy-cross are not installed")
    source = Path("probes/delegates/scalar.py").resolve()

    oracle = run_cli("run", str(source), "--skip-check")
    delegated = run_cli("run", str(source), "--skip-check", "--delegate", "micropython")

    assert oracle.returncode == 0
    assert delegated.returncode == 0, delegated.stderr
    assert delegated.stdout == oracle.stdout == "delegate-scalar 42 45 21\n"


@needs_clang
def test_mojo_delegate_reuses_the_binding_export_lane(tmp_path: Path) -> None:
    source = write_case(tmp_path, "mathmod.py", "def add(a: int, b: int) -> int:\n    return a + b\n")

    got = run_cli("compile", str(source), "--skip-check", "--delegate", "mojo", "-o", str(tmp_path / "mathmod"))

    assert got.returncode == 0, got.stderr
    assert (tmp_path / "mathmod_binding.h").is_file()
    assert (
        list(tmp_path.glob("libmathmod.so*"))
        or list(tmp_path.glob("libmathmod.dylib*"))
        or (tmp_path / "mathmod.dll").is_file()
    )


def test_mojo_binding_exports_a_mojo_consumer(tmp_path: Path) -> None:
    if shutil.which("mojo") is None or sys.platform == "win32":
        pytest.skip("matching mojo toolchain not installed")
    source = write_case(tmp_path, "mathmod.py", "def add(a: int, b: int) -> int:\n    return a + b\n")

    built = run_cli("compile", str(source), "--skip-check", "--delegate", "mojo", "-o", str(tmp_path / "mathmod"))
    assert built.returncode == 0, built.stderr
    libraries = [
        path
        for path in list(tmp_path.glob("libmathmod.so*")) + list(tmp_path.glob("libmathmod.dylib*"))
        if not path.name.endswith(".o")
    ]
    assert libraries
    consumer = write_case(
        tmp_path,
        "consumer.mojo",
        "from std.ffi import OwnedDLHandle, c_long_long\n"
        "\n"
        "def main() raises:\n"
        f'    var lib = OwnedDLHandle("{libraries[0].as_posix()}")\n'
        '    var add = lib.get_function[c_long_long]("ps_export_add")\n'
        "    print(add(c_long_long(20), c_long_long(22)))\n",
    )

    got = subprocess.run(["mojo", "run", str(consumer)], capture_output=True, text=True, check=False)

    assert got.returncode == 0, got.stderr
    assert got.stdout == "42\n"
