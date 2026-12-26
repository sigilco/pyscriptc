"""The single-file compile closes over the script's sibling modules.

`python main.py` puts the script's own directory at the head of
`sys.path`, so the modules and packages beside the script resolve as
plain imports. The compile closes over the same set: a sibling the
program imports at module level lowers natively into the binary instead
of routing the import to the island, and the files the program never
imports never enter the graph - a broken or unparseable sibling cannot
block the compile, exactly the way the interpreter never reads it.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

needs_clang = pytest.mark.skipif(shutil.which("clang") is None, reason="needs clang")


def compile_cli(source_path: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    from tests.test_gates import ENV

    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(source_path), *flags],
        cwd=ROOT,
        env=dict(ENV),
        capture_output=True,
        text=True,
    )


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def links_libpython(binary: Path) -> bool:
    proc = subprocess.run(["ldd", str(binary)], capture_output=True, text=True)
    return "libpython" in proc.stdout


@needs_clang
def test_flat_sibling_import_compiles_native(tmp_path: Path) -> None:
    write(tmp_path / "helper.py", "def answer() -> int:\n    return 42\n")
    script = write(
        tmp_path / "main.py",
        "from helper import answer\n\n\ndef main() -> None:\n    print(answer())\n\n\nmain()\n",
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert "is not in the closed import table" not in got.stderr
    assert not links_libpython(out), "the binary must not need the island for a sibling import"
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "42"


@needs_clang
def test_transitive_sibling_chain_compiles_native(tmp_path: Path) -> None:
    write(tmp_path / "chain_b.py", "def deep() -> int:\n    return 41\n")
    write(
        tmp_path / "chain_a.py",
        "from chain_b import deep\n\n\ndef mid() -> int:\n    return deep() + 1\n",
    )
    script = write(
        tmp_path / "main.py",
        "from chain_a import mid\n\n\ndef main() -> None:\n    print(mid())\n\n\nmain()\n",
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert not links_libpython(out)
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "42"


@needs_clang
def test_sibling_package_compiles_native(tmp_path: Path) -> None:
    write(tmp_path / "sidepkg" / "__init__.py", "def pkg_answer() -> int:\n    return 7\n")
    script = write(
        tmp_path / "main.py",
        "from sidepkg import pkg_answer\n\n\ndef main() -> None:\n    print(pkg_answer())\n\n\nmain()\n",
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert not links_libpython(out)
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "7"


@needs_clang
def test_broken_unimported_sibling_does_not_block(tmp_path: Path) -> None:
    write(tmp_path / "broken.py", "def broken(: syntax error\n")
    write(tmp_path / "helper.py", "def answer() -> int:\n    return 5\n")
    script = write(
        tmp_path / "main.py",
        "from helper import answer\n\n\ndef main() -> None:\n    print(answer())\n\n\nmain()\n",
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "5"


@needs_clang
def test_non_identifier_sibling_is_skipped(tmp_path: Path) -> None:
    write(tmp_path / "my-script.py", "not importable python at all ::\n")
    write(tmp_path / "helper.py", "def answer() -> int:\n    return 3\n")
    script = write(
        tmp_path / "main.py",
        "from helper import answer\n\n\ndef main() -> None:\n    print(answer())\n\n\nmain()\n",
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "3"


@needs_clang
def test_unreached_siblings_stay_silent(tmp_path: Path) -> None:
    write(tmp_path / "unrelated.py", "X = 1\n")
    write(tmp_path / "helper.py", "def answer() -> int:\n    return 9\n")
    script = write(
        tmp_path / "main.py",
        "from helper import answer\n\n\ndef main() -> None:\n    print(answer())\n\n\nmain()\n",
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    assert "pruned" not in got.stderr
    assert "unrelated" not in got.stderr


@needs_clang
def test_lone_file_compile_is_unchanged(tmp_path: Path) -> None:
    script = write(tmp_path / "solo.py", "def main() -> None:\n    print('solo')\n\n\nmain()\n")
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out))
    assert got.returncode == 0, got.stderr
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "solo"


def test_sibling_units_discovery_skips_non_identifiers(tmp_path: Path) -> None:
    from pyscriptc.package import _discover_sibling_units

    write(tmp_path / "helper.py", "X = 1\n")
    write(tmp_path / "my-script.py", "X = 2\n")
    write(tmp_path / ".hidden.py", "X = 3\n")
    write(tmp_path / "pkg" / "__init__.py", "X = 4\n")
    script = write(tmp_path / "main.py", "print('x')\n")
    units = _discover_sibling_units(script)
    names = sorted(name for name, _p, _ip in units)
    assert names == ["helper", "pkg"]


@needs_clang
def test_island_policy_wins_over_sibling_closure(tmp_path: Path) -> None:
    write(tmp_path / "containers_mod.py", "def make_list():\n    return [1, 2, 3]\n")
    write(tmp_path / "pyscriptc.toml", '[imports]\ncontainers_mod = "island"\n')
    script = write(
        tmp_path / "main.py",
        (
            "import containers_mod\n\n\ndef main() -> None:\n"
            "    nums: list[int] = containers_mod.make_list()\n    print(len(nums))\n\n\nmain()\n"
        ),
    )
    out = tmp_path / "out"
    got = compile_cli(script, "--skip-check", "--emit", "bin", "-o", str(out), "--allow-host-libpython")
    assert got.returncode == 0, got.stderr
    assert links_libpython(out), "an island-pinned sibling must stay on the island"
    run = subprocess.run([str(out)], capture_output=True, text=True)
    assert run.stdout.strip() == "3"


def test_dunder_files_are_never_siblings(tmp_path: Path) -> None:
    from pyscriptc.package import _discover_sibling_units

    write(tmp_path / "__main__.py", "print('x')\n")
    write(tmp_path / "__init__.py", "X = 1\n")
    write(tmp_path / "helper.py", "X = 2\n")
    script = write(tmp_path / "prog.py", "print('y')\n")
    names = [name for name, _p, _ip in _discover_sibling_units(script)]
    assert names == ["helper"]


def test_crowded_scan_skips_package_probes_for_non_modules(tmp_path: Path, monkeypatch) -> None:
    from pyscriptc.package import _discover_sibling_units

    write(tmp_path / "helper.py", "X = 1\n")
    write(tmp_path / "pkg" / "__init__.py", "X = 2\n")
    for index in range(200):
        write(tmp_path / f"artifact-{index}.txt", "x\n")
    script = write(tmp_path / "main.py", "print('x')\n")

    original = Path.is_file
    calls = 0

    def counting_is_file(self: Path, *args, **kwargs) -> bool:
        nonlocal calls
        calls += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", counting_is_file)
    names = sorted(name for name, _p, _ip in _discover_sibling_units(script))
    assert names == ["helper", "pkg"]
    # The scan itself needs only the directory check and the one plausible
    # package probe. Before #2496 the 200 generated artifacts each paid a
    # `<name>/__init__.py` stat even though their dotted names cannot be
    # packages.
    assert calls <= 4
