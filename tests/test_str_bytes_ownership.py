# SPDX-License-Identifier: Apache-2.0
"""Ownership of str/bytes element reads and slice temporaries (issue #2674)."""

from __future__ import annotations

import resource
import subprocess
from pathlib import Path

from tests.test_gates import compile_run, run_cli, write_case


def _oracle(source: str) -> str:
    namespace: dict[str, object] = {}
    exec(compile(source, "<probe>", "exec"), namespace)
    main = namespace["main"]
    value = main()
    return f"{value}\n"


def _peak_capped(binary: Path, cap_mb: int) -> int:
    def preexec() -> None:
        cap = cap_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    proc = subprocess.run([str(binary)], capture_output=True, preexec_fn=preexec)
    return proc.returncode


def _scale_probe(tmp_path: Path, name: str, source: str) -> None:
    path = write_case(tmp_path, name, source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == _oracle(source)
    assert _peak_capped(tmp_path / "main", 20) == 0


def test_str_index_releases_the_read_reference(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    total = 0",
            "    for _ in range(20000):",
            "        w = 'a' * 1000",
            "        for i in range(10):",
            "            total += ord(w[i])",
            "    return total",
            "",
        ]
    )
    _scale_probe(tmp_path, "str_index_scale.py", source)


def test_mir_str_index_releases_the_read_reference(tmp_path: Path) -> None:
    long_ascii = "a" * 1000
    source = "\n".join(
        [
            "def main() -> int:",
            "    total = 0",
            "    for j in range(20000):",
            f"        w = '{long_ascii}' + str(j)",
            "        for i in range(3):",
            "            total += ord(w[i])",
            "    return total",
            "",
        ]
    )
    path = write_case(tmp_path, "mir_str_index_scale.py", source)
    mir_path = tmp_path / "mir_str_index_scale.mir"
    mir = run_cli("build", str(path), "--skip-check", "--emit", "mir", "-o", str(mir_path))
    assert mir.returncode == 0, mir.stderr
    assert "skipped (direct path): main" not in mir_path.read_text(encoding="utf-8")
    _scale_probe(tmp_path, "mir_str_index_scale.py", source)


def test_issue_repro_does_not_trip_the_retain_canary(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    w = 'a' * 1000000",
            "    t = 0",
            "    for i in range(1000000):",
            "        t += ord(w[i])",
            "    return t",
            "",
        ]
    )
    path = write_case(tmp_path, "issue2674_repro.py", source)
    got = compile_run(tmp_path, path, "main")
    assert got.returncode == 0, got.stderr
    assert got.stdout == "97000000\n"


def test_bytes_index_releases_the_read_reference(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    total = 0",
            "    for _ in range(20000):",
            "        w = b'a' * 1000",
            "        for i in range(10):",
            "            total += w[i]",
            "    return total",
            "",
        ]
    )
    _scale_probe(tmp_path, "bytes_index_scale.py", source)


def test_str_slice_compare_releases_the_slice(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    w = 'a' * 1000",
            "    total = 0",
            "    for _ in range(30000):",
            "        if w[0:900] == 'abc':",
            "            total += 1",
            "    return total",
            "",
        ]
    )
    _scale_probe(tmp_path, "str_slice_scale.py", source)


def test_bytes_slice_compare_releases_the_slice(tmp_path: Path) -> None:
    source = "\n".join(
        [
            "def main() -> int:",
            "    w = b'a' * 1000",
            "    total = 0",
            "    for _ in range(30000):",
            "        if w[0:900] == b'abc':",
            "            total += 1",
            "    return total",
            "",
        ]
    )
    _scale_probe(tmp_path, "bytes_slice_scale.py", source)
