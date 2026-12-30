# SPDX-License-Identifier: Apache-2.0
"""Owned str/bytes inputs end at the indexing call.

`ps_str_get` and `ps_buf_at` borrow their input while they copy or read the
answer. The evaluation that produced the input still owns one reference, so
the emitter must release it after the call; otherwise every `s[i]` in a loop
leaks one count and the backing canary eventually aborts.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_debug import ENV, run_cli


def _compile_llvm(tmp_path: Path, name: str, source: str, env: dict[str, str] | None = None) -> str:
    path = tmp_path / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    out = tmp_path / f"{name}.ll"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "llvm", "-o", str(out), env=env)
    assert got.returncode == 0, got.stderr
    return out.read_text(encoding="utf-8")


def test_str_index_releases_the_source_evaluation(tmp_path: Path) -> None:
    llvm = _compile_llvm(
        tmp_path,
        "strindex",
        """def main() -> None:
    s: str = "abc"
    s = s + ""
    print(s[1])

main()
""",
    )
    match = re.search(
        r"call void @ps_str_get\([^\n]*\n(?:[^\n]*\n){0,8}?[^\n]*call void @ps_rt_str_release",
        llvm,
    )
    assert match, "ps_str_get borrow is not followed by the source evaluation release"


def test_direct_lane_str_index_releases_the_source_evaluation(tmp_path: Path) -> None:
    llvm = _compile_llvm(
        tmp_path,
        "strindex_direct",
        """def main() -> None:
    s: str = "abc"
    s = s + ""
    print(s[1])

main()
""",
        env={**ENV, "PYSC_MIR": "0"},
    )
    match = re.search(
        r"call void @ps_str_get\([^\n]*\n(?:[^\n]*\n){0,8}?[^\n]*call void @ps_rt_str_release",
        llvm,
    )
    assert match, "direct-lane ps_str_get borrow is not followed by the source evaluation release"


def test_bytes_index_releases_the_source_evaluation(tmp_path: Path) -> None:
    llvm = _compile_llvm(
        tmp_path,
        "bytesindex",
        """def main() -> None:
    b: bytes = b"abc"
    b = b + b""
    print(b[1])

main()
""",
    )
    match = re.search(
        r"call i64 @ps_buf_at\([^\n]*\n(?:[^\n]*\n){0,8}?[^\n]*call void @ps_rt_str_release",
        llvm,
    )
    assert match, "ps_buf_at borrow is not followed by the source evaluation release"
