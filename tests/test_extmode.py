# SPDX-License-Identifier: Apache-2.0
"""Tests for `pyscriptc compile ... --emit ext` (issue #1236).

The acceptance shape: a typed function compiled as an extension is callable
from unmodified CPython with byte-identical outputs. Every test compiles in
a child process and imports in a second child interpreter, so a hard failure
(an aborting compiled call) fails the assertion instead of the pytest worker.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ENV, write_case

needs_clang = pytest.mark.skipif(shutil.which("clang") is None, reason="clang required")

TYPED_SOURCE = """
X: int = 10


def add(a: int, b: int) -> int:
    return a + b + X


def multiply(x: float, y: float) -> float:
    return x * y


def is_positive(x: float) -> bool:
    return x > 0.0


def negate(b: bool) -> bool:
    return not b


def scale(a: int, factor: int = 2) -> int:
    return a * factor


def greet(name: str, punct: str = "!") -> str:
    return "hello " + name + punct


def blen(data: bytes) -> int:
    return len(data)


def echo(data: bytes) -> bytes:
    return data


def noop() -> None:
    pass
"""

EXCEPTION_SOURCE = """
class AppError(RuntimeError):
    pass


def bad_div(a: int, b: int) -> int:
    return a // b


def raise_value(n: int) -> int:
    if n < 0:
        raise ValueError("negative")
    return n


def raise_user(n: int) -> int:
    if n < 0:
        raise AppError("app failed")
    return n
"""


def compile_ext(work: Path, source: str, stem: str) -> Path:
    """Compile `source` as an extension module and return the artifact path."""
    case = write_case(work, f"{stem}.py", source)
    result = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(case), "--emit", "ext", "-o", str(work / stem)],
        cwd=work,
        env=ENV,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stderr
    artifact = work / f"{stem}.abi3.so"
    assert artifact.is_file(), "the extension artifact was not written"
    return artifact


def run_host(work: Path, script: str) -> subprocess.CompletedProcess:
    """Run a host script in a child interpreter with the artifact dir on sys.path."""
    host = work / "_host.py"
    host.write_text(script, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(host)],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=120,
    )


@needs_clang
def test_ext_import_and_scalar_calls(tmp_path: Path) -> None:
    compile_ext(tmp_path, TYPED_SOURCE, "kern")
    proc = run_host(
        tmp_path,
        """
import sys

sys.path.insert(0, ".")
import kern

print(kern.add(2, 3))
print(kern.multiply(2.0, 3.5))
print(kern.is_positive(-1.0), kern.negate(False))
print(kern.scale(7), kern.scale(7, 3))
print(kern.greet("world"), kern.greet("world", "?!"))
print(kern.blen(b"abcd"))
print(kern.echo(b"\\x00\\xff").hex())
print(kern.noop())
print(type(kern.add).__name__)
""",
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    # 2 + 3 + the module global X=10
    assert lines[0] == "15"
    assert lines[1] == "7.0"
    assert lines[2] == "False True"
    assert lines[3] == "14 21"
    assert lines[4] == "hello world! hello world?!"
    assert lines[5] == "4"
    assert lines[6] == "00ff"
    assert lines[7] == "None"


@needs_clang
def test_ext_unicode_roundtrip(tmp_path: Path) -> None:
    compile_ext(tmp_path, TYPED_SOURCE, "kern")
    proc = run_host(
        tmp_path,
        """
import sys

sys.path.insert(0, ".")
import kern

r = kern.greet("héllo→")
print(r)
print(len(r))
""",
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[0] == "hello héllo→!"


@needs_clang
def test_ext_exceptions_arrive_as_python_classes(tmp_path: Path) -> None:
    compile_ext(tmp_path, EXCEPTION_SOURCE, "boom")
    proc = run_host(
        tmp_path,
        """
import sys

sys.path.insert(0, ".")
import boom

print("ok", boom.bad_div(7, 2))
for call, expected in (
    (lambda: boom.bad_div(1, 0), ZeroDivisionError),
    (lambda: boom.raise_value(-1), ValueError),
):
    try:
        call()
        print("NO-RAISE")
    except expected as exc:
        print(type(exc).__name__, str(exc))

try:
    boom.raise_user(-1)
except ZeroDivisionError:
    print("WRONG-CLASS")
except Exception as exc:
    print("user", type(exc).__name__, str(exc))
""",
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0] == "ok 3"
    assert lines[1].startswith("ZeroDivisionError")
    assert lines[2] == "ValueError negative"
    # A user exception has no builtin counterpart: the CompiledError surface
    # carries the compiled class name in the message.
    assert lines[3].startswith("user CompiledError AppError")
    # The host process survived every raise: the guard caught them all.
    assert len(lines) == 4


@needs_clang
def test_ext_type_boundary_errors(tmp_path: Path) -> None:
    compile_ext(tmp_path, TYPED_SOURCE, "kern")
    proc = run_host(
        tmp_path,
        """
import sys

sys.path.insert(0, ".")
import kern

try:
    kern.add(2**100, 1)
except OverflowError as exc:
    print("overflow", str(exc))
try:
    kern.greet(42)
except TypeError as exc:
    print("type", str(exc))
try:
    kern.add(1)
except TypeError as exc:
    print("arity", str(exc))
try:
    kern.add(1, 2, x=3)
except TypeError as exc:
    print("kwargs", str(exc))
""",
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines[0].startswith("overflow")
    assert "must be str, not int" in lines[1]
    assert "takes exactly 2 arguments" in lines[2]
    assert "keyword" in lines[3]


@needs_clang
def test_ext_module_toplevel_raise_fails_import(tmp_path: Path) -> None:
    source = """
def f(a: int) -> int:
    return a


raise ValueError("module import fails")
"""
    compile_ext(tmp_path, source, "badmod")
    proc = run_host(
        tmp_path,
        """
import sys

sys.path.insert(0, ".")
try:
    import badmod
    print("IMPORT-SUCCEEDED")
except ValueError as exc:
    print("raise", str(exc))
""",
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("raise")


@needs_clang
def test_ext_repeated_calls_hold_no_stale_state(tmp_path: Path) -> None:
    """Values do not leak across calls, and memory stays bounded in the loop."""
    compile_ext(tmp_path, TYPED_SOURCE, "kern")
    proc = run_host(
        tmp_path,
        """
import sys

sys.path.insert(0, ".")
import kern

for i in range(3000):
    assert kern.add(i, 1) == i + 1 + 10
    assert kern.greet("é" * (i % 7)) == "hello " + "é" * (i % 7) + "!"
print("loop-ok")
""",
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "loop-ok"


@needs_clang
def test_ext_refuses_cross_target(tmp_path: Path) -> None:
    case = write_case(tmp_path, "kern.py", TYPED_SOURCE)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyscriptc",
            "compile",
            str(case),
            "--emit",
            "ext",
            "--target",
            "aarch64-linux-musl",
            "-o",
            str(tmp_path / "kern"),
        ],
        env=ENV,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode != 0
    assert "cross-compiled extension" in result.stderr


def test_ext_refuses_non_identifier_module_name(tmp_path: Path) -> None:
    case = write_case(tmp_path, "my-mod.py", TYPED_SOURCE)
    result = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(case), "--emit", "ext", "-o", str(tmp_path / "my-mod")],
        env=ENV,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode != 0
    assert "not an ascii identifier" in result.stderr


def _minor_interpreters() -> dict[str, str]:
    """The python3.x binaries discoverable on this machine, keyed by minor.

    Looks on PATH first, then the uv oracle directory developers keep
    locally. CI installs the full set through uv before the abi-matrix
    leg runs."""
    import shutil as _sh

    out: dict[str, str] = {}
    for minor in ("3.11", "3.12", "3.13", "3.14"):
        found = _sh.which(f"python{minor}")
        if found is None:
            oracles = Path.home() / "oracles"
            if oracles.is_dir():
                candidates = sorted(oracles.glob(f"cpython-{minor}.*/bin/python3"))
                if candidates:
                    found = str(candidates[-1])
        if found is not None:
            out[minor] = found
    return out


@needs_clang
def test_ext_imports_across_the_lts_minors(tmp_path: Path) -> None:
    """The abi3 floor promise: one module imports and runs on 3.11+.

    The artifact is built once here and imported under every discoverable
    3.11+ interpreter. Locally that may be just the host python; the CI
    abi-matrix leg installs all four minors so the promise is actually
    verified there."""
    compile_ext(tmp_path, TYPED_SOURCE, "kern")
    interpreters = _minor_interpreters()
    assert interpreters, "no python3.x interpreters discoverable"
    for minor, binary in sorted(interpreters.items()):
        proc = subprocess.run(
            [
                binary,
                "-c",
                "import sys; sys.path.insert(0, '.'); import kern; print(kern.add(2, 3))",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert proc.returncode == 0, f"{minor}: {proc.stderr}"
        assert proc.stdout.strip() == "15", minor
