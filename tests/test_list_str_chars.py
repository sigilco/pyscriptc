# SPDX-License-Identifier: Apache-2.0
"""`list(str)` lowers through the runtime's direct character expansion."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.test_debug import run_cli


def test_list_str_expansion_matches_cpython(tmp_path: Path) -> None:
    path = tmp_path / "chars.py"
    path.write_text(
        """def main() -> None:
    xs: list[str] = list("aé🙂")
    print(len(xs))
    print(xs[0])
    print(xs[1])
    print(xs[2])
    print(len(list("")))


main()
""",
        encoding="utf-8",
    )
    binary = tmp_path / "chars"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "bin", "-o", str(binary))
    assert got.returncode == 0, got.stderr
    native = subprocess.run([str(binary)], capture_output=True)
    oracle = subprocess.run([sys.executable, str(path)], capture_output=True)
    assert (native.stdout, native.stderr, native.returncode) == (oracle.stdout, oracle.stderr, oracle.returncode)


def test_list_str_expansion_uses_the_runtime_helper(tmp_path: Path) -> None:
    path = tmp_path / "chars.py"
    path.write_text(
        """def main() -> None:
    xs: list[str] = list("abc")
    print(len(xs))


main()
""",
        encoding="utf-8",
    )
    out = tmp_path / "chars.ll"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(out))
    assert got.returncode == 0, got.stderr
    llvm = out.read_text(encoding="utf-8")
    assert "call ptr @ps_str_chars" in llvm
    assert "call void @ps_seq_push" not in llvm
