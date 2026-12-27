"""Tests for `pyscriptc compile ... --emit binding` (issue #457)."""

from __future__ import annotations

import importlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import run_cli, write_case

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

# Runs in a child interpreter, like the issue #604 repro: the unfixed binding
# exits that process from inside the ctypes call, which would take the pytest
# worker with it. A child keeps the failure a normal assertion.
EXCEPTION_HOST = """
import sys

sys.path.insert(0, ".")
import boom_binding as mod

print("ok", mod.bad_div(7, 2), flush=True)
for call, expected in (
    (lambda: mod.bad_div(1, 0), ZeroDivisionError),
    (lambda: mod.raise_value(-1), ValueError),
    (lambda: mod.raise_user(-1), mod.CompiledError),
):
    try:
        call()
    except expected as exc:
        caught = type(exc).__name__
        print("caught", caught, str(exc), getattr(exc, "compiled_class", "-"), sep="|", flush=True)
    else:
        print("missed", expected.__name__, flush=True)
print("still alive", mod.raise_value(3), flush=True)
"""

INIT_EXCEPTION_SOURCE = """
def add(a: int, b: int) -> int:
    return a + b


raise ValueError("module init failed")
"""

INIT_EXCEPTION_HOST = """
import sys

sys.path.insert(0, ".")
try:
    import initboom_binding  # noqa: F401
    print("imported", flush=True)
except ValueError as exc:
    print("import raised", type(exc).__name__, str(exc), sep="|", flush=True)
print("still alive", flush=True)
"""

BUFFER_SOURCE = """
def echo(text: str) -> str:
    return text


def join_bytes(left: bytes, right: bytes) -> bytes:
    return left + right


def greet(name: str = "world") -> str:
    return "hello " + name
"""


ISLAND_EXPORT_SOURCE = """
class Holder:
    def __init__(self) -> None:
        self.v = 1


H = Holder()
X: int = H.v


def add(a: int, b: int) -> int:
    return a + b
"""


MIXED_SOURCE = """
def add(a: int, b: int) -> int:
    return a + b


def greet(name: str) -> str:
    return name


def process_items(items: list[int]) -> int:
    return len(items)


class Counter:
    val: int

    def inc(self) -> int:
        self.val = self.val + 1
        return self.val
"""


@needs_clang
def test_binding_compile_import_and_compare(tmp_path: Path) -> None:
    path = write_case(tmp_path, "mathmod.py", TYPED_SOURCE)
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check")
    assert got.returncode == 0, got.stderr

    binding_path = tmp_path / "mathmod_binding.py"
    assert binding_path.is_file()
    assert got.stdout.strip() == str(binding_path)

    # The shared library was produced next to the binding module
    shlibs = [f for f in tmp_path.glob("libmathmod.*") if f.suffix in (".dylib", ".so", ".dll")]
    assert len(shlibs) == 1
    assert shlibs[0].suffix in (".dylib", ".so", ".dll")

    # Import both the original source and the binding, and compare results
    sys.path.insert(0, str(tmp_path))
    try:
        source_mod = importlib.import_module("mathmod")
        binding_mod = importlib.import_module("mathmod_binding")

        # Compare int operations
        assert binding_mod.add(5, 7) == source_mod.add(5, 7)
        assert binding_mod.add(a=5, b=7) == 22

        # Compare float operations
        assert binding_mod.multiply(3.5, 2.0) == source_mod.multiply(3.5, 2.0)
        assert binding_mod.is_positive(1.5) == source_mod.is_positive(1.5)
        assert binding_mod.is_positive(-1.5) == source_mod.is_positive(-1.5)

        # Compare bool operations
        assert binding_mod.negate(True) == source_mod.negate(True)
        assert binding_mod.negate(False) == source_mod.negate(False)

        # Compare default arguments and keyword calls
        assert binding_mod.scale(10) == source_mod.scale(10)
        assert binding_mod.scale(10, 5) == source_mod.scale(10, 5)
        assert binding_mod.scale(a=10, factor=5) == source_mod.scale(a=10, factor=5)

        # None return
        assert binding_mod.noop() is None

        # Check argtypes and restype exposed on plain callables
        import ctypes

        assert binding_mod.add.argtypes == [ctypes.c_int64, ctypes.c_int64]
        assert binding_mod.add.restype == ctypes.c_int64
        assert binding_mod.is_positive.argtypes == [ctypes.c_double]
        assert binding_mod.is_positive.restype == ctypes.c_bool
        assert binding_mod.negate.argtypes == [ctypes.c_bool]
        assert binding_mod.negate.restype == ctypes.c_bool

        # Check __all__ and CompiledError
        assert issubclass(binding_mod.CompiledError, RuntimeError)
        assert "add" in binding_mod.__all__
        assert "CompiledError" in binding_mod.__all__
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("mathmod", None)
        sys.modules.pop("mathmod_binding", None)


@needs_clang
def test_binding_skipped_functions_and_summary(tmp_path: Path) -> None:
    path = write_case(tmp_path, "mixed.py", MIXED_SOURCE)
    dbg_dir = tmp_path / "dbg"
    got = run_cli(
        "compile",
        str(path),
        "--emit",
        "binding",
        "--skip-check",
        "--debug-dir",
        str(dbg_dir),
    )
    assert got.returncode == 0, got.stderr

    binding_path = tmp_path / "mixed_binding.py"
    assert binding_path.is_file()
    content = binding_path.read_text()

    # Docstring contains named notes for skipped items
    assert "Skipped:" in content
    assert "process_items" in content
    assert "Counter" in content

    # Compatible function is exported and callable
    sys.path.insert(0, str(tmp_path))
    try:
        binding_mod = importlib.import_module("mixed_binding")
        assert binding_mod.add(10, 20) == 30
        assert binding_mod.greet("ctypes") == "ctypes"
        assert not hasattr(binding_mod, "process_items")
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("mixed_binding", None)

    # Check compile summary carries nonzero skipped count
    summary = json.loads((dbg_dir / "summary.json").read_text())
    assert "binding" in summary
    assert summary["binding"]["emitted"] == ["add", "greet"]
    assert summary["binding"]["skippedCount"] >= 2
    assert summary["bindingSkipped"] >= 2


@needs_clang
def test_binding_out_dir_option(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    out_dir = tmp_path / "dist"
    src_dir.mkdir()
    out_dir.mkdir()
    path = write_case(src_dir, "libmod.py", TYPED_SOURCE)

    got = run_cli(
        "compile",
        str(path),
        "--emit",
        "binding",
        "--skip-check",
        "--out-dir",
        str(out_dir),
    )
    assert got.returncode == 0, got.stderr

    expected_binding = out_dir / "libmod_binding.py"
    assert expected_binding.is_file()
    assert got.stdout.strip() == str(expected_binding)
    shlibs = [f for f in out_dir.glob("liblibmod.*") if f.suffix in (".dylib", ".so", ".dll")]
    assert len(shlibs) == 1


@needs_clang
def test_binding_explicit_output_path(tmp_path: Path) -> None:
    src = tmp_path / "calc.py"
    out = tmp_path / "custom" / "mycalc_binding.py"
    write_case(tmp_path, "calc.py", "def add(a: int, b: int) -> int: return a + b\n")

    got = run_cli(
        "compile",
        str(src),
        "--emit",
        "binding",
        "--skip-check",
        "-o",
        str(out),
    )
    assert got.returncode == 0, got.stderr
    assert out.is_file()
    assert got.stdout.strip() == str(out)
    shlibs = [f for f in out.parent.glob("libmycalc.*") if f.suffix in (".dylib", ".so", ".dll")]
    assert len(shlibs) == 1


@needs_clang
def test_binding_exceptions_reach_the_host(tmp_path: Path) -> None:
    """A raise inside a compiled function is a Python exception, not an exit (#604)."""
    path = write_case(tmp_path, "boom.py", EXCEPTION_SOURCE)
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check")
    assert got.returncode == 0, got.stderr

    proc = subprocess.run(
        [sys.executable, "-c", EXCEPTION_HOST],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert proc.stdout.splitlines() == [
        "ok 3",
        "caught|ZeroDivisionError|division by zero|-",
        "caught|ValueError|negative|-",
        "caught|CompiledError|app failed|AppError",
        "still alive 3",
    ], (proc.stdout, proc.stderr)


@needs_clang
def test_binding_module_init_exception_reaches_the_importer(tmp_path: Path) -> None:
    """A raise in a module-level statement surfaces at import, not as an exit (#604)."""
    path = write_case(tmp_path, "initboom.py", INIT_EXCEPTION_SOURCE)
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check")
    assert got.returncode == 0, got.stderr

    proc = subprocess.run(
        [sys.executable, "-c", INIT_EXCEPTION_HOST],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert proc.stdout.splitlines() == [
        "import raised|ValueError|module init failed",
        "still alive",
    ], (proc.stdout, proc.stderr)


@needs_clang
def test_binding_sanitize_smoke(tmp_path: Path) -> None:
    src = tmp_path / "san.py"
    write_case(tmp_path, "san.py", "def add(a: int, b: int) -> int: return a + b\n")

    got = run_cli(
        "compile",
        str(src),
        "--emit",
        "binding",
        "--skip-check",
        "--sanitize",
        "address",
    )
    assert got.returncode == 0, got.stderr
    binding = tmp_path / "san_binding.py"
    assert binding.is_file()


@needs_clang
def test_binding_round_trips_str_and_bytes(tmp_path: Path) -> None:
    path = write_case(tmp_path, "buffermod.py", BUFFER_SOURCE)
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check")
    assert got.returncode == 0, got.stderr

    sys.path.insert(0, str(tmp_path))
    try:
        binding_mod = importlib.import_module("buffermod_binding")
        assert binding_mod.echo("hé") == "hé"
        assert binding_mod.echo("") == ""
        assert binding_mod.join_bytes(b"a\x00b", b"cd") == b"a\x00bcd"
        assert binding_mod.join_bytes(b"", b"") == b""
        assert binding_mod.greet() == "hello world"
        assert binding_mod.greet("ctypes") == "hello ctypes"
    finally:
        sys.path.remove(str(tmp_path))
        sys.modules.pop("buffermod_binding", None)


@needs_clang
def test_binding_refuses_island_exports(tmp_path: Path) -> None:
    path = write_case(tmp_path, "islandmod.py", ISLAND_EXPORT_SOURCE)
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check", "--fallback=cpython")

    assert got.returncode == 1
    assert "PS4310" in got.stderr
    assert "add" in got.stderr
    assert "module top level is island" in got.stderr
    assert not (tmp_path / "islandmod_binding.py").exists()


@needs_clang
def test_binding_header_supports_a_c_foreign_consumer(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "mathmod.py",
        BUFFER_SOURCE
        + "\n"
        + "def add(a: int, b: int) -> int:\n    return a + b\n"
        + "def bad_div(a: int, b: int) -> int:\n    return a // b\n",
    )
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check")
    assert got.returncode == 0, got.stderr

    header = tmp_path / "mathmod_binding.h"
    modulemap = tmp_path / "module.modulemap"
    assert header.is_file()
    assert modulemap.is_file()
    header_text = header.read_text(encoding="utf-8")
    assert "int64_t ps_export_add(int64_t p0, int64_t p1);" in header_text
    assert "ps_bind_str ps_export_echo(ps_bind_str p0);" in header_text
    assert "void *ps_bind_alloc(int64_t len);" in header_text
    assert 'header "mathmod_binding.h"' in modulemap.read_text(encoding="utf-8")

    consumer = tmp_path / "consumer.c"
    consumer.write_text(
        '#include "mathmod_binding.h"\n'
        "#include <stdio.h>\n"
        "#include <string.h>\n"
        "int main(void) {\n"
        "    ps_bind_init();\n"
        '    ps_bind_str in = {5, (char *)"hello", 5, 0};\n'
        "    ps_bind_str out = ps_export_echo(in);\n"
        "    int64_t sum = ps_export_add(20, 22);\n"
        "    ps_export_bad_div(1, 0);\n"
        '    printf("%lld:%.*s:%lld:%s\\n", (long long)sum, (int)out.len, out.data,\n'
        "           (long long)out.nchars, ps_bind_name());\n"
        "    ps_bind_clear();\n"
        "    ps_bind_free(out.data);\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )
    library = next(path for path in tmp_path.glob("libmathmod.*") if path.suffix in (".so", ".dylib", ".dll"))
    exe = tmp_path / "consumer"
    cc = shutil.which("clang") or shutil.which("cc")
    assert cc is not None
    built = subprocess.run(
        [cc, str(consumer), str(library), "-o", str(exe), f"-Wl,-rpath,{tmp_path}"],
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(exe)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "42:hello:5:ZeroDivisionError\n"


@pytest.mark.skipif(sys.platform != "darwin" or shutil.which("swiftc") is None, reason="Swift host required")
def test_binding_modulemap_supports_a_swift_foreign_consumer(tmp_path: Path) -> None:
    source = (
        BUFFER_SOURCE
        + "\n"
        + "def add(a: int, b: int) -> int:\n    return a + b\n"
        + "def bad_div(a: int, b: int) -> int:\n    return a // b\n"
    )
    path = write_case(tmp_path, "mathmod.py", source)
    got = run_cli("compile", str(path), "--emit", "binding", "--skip-check")
    assert got.returncode == 0, got.stderr

    consumer = tmp_path / "consumer.swift"
    consumer.write_text(
        "import mathmodBinding\n\n"
        "ps_bind_init()\n"
        "let sum = ps_export_add(20, 22)\n"
        "var inputBytes: [CChar] = [104, 101, 108, 108, 111]\n"
        "let input = inputBytes.withUnsafeMutableBufferPointer { buffer in\n"
        "    ps_bind_str(len: Int64(buffer.count), data: buffer.baseAddress, nchars: Int64(buffer.count), flags: 0)\n"
        "}\n"
        "let output = ps_export_echo(input)\n"
        "_ = ps_export_bad_div(1, 0)\n"
        'var errorName = "none"\n'
        "if let name = ps_bind_name() {\n"
        "    errorName = String(cString: name)\n"
        "}\n"
        'print("\\(sum):\\(output.len):\\(errorName)")\n'
        "ps_bind_clear()\n"
        "ps_bind_free(output.data)\n",
        encoding="utf-8",
    )
    library = next(path for path in tmp_path.glob("libmathmod.*") if path.suffix in (".so", ".dylib", ".dll"))
    exe = tmp_path / "swift-consumer"
    built = subprocess.run(
        [
            shutil.which("swiftc") or "swiftc",
            str(consumer),
            "-I",
            str(tmp_path),
            str(library),
            "-o",
            str(exe),
            "-Xlinker",
            "-rpath",
            "-Xlinker",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    ran = subprocess.run([str(exe)], capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == "42:5:ZeroDivisionError\n"
