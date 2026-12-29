# SPDX-License-Identifier: Apache-2.0
"""The always-compiles default (issue #2231).

A compile that cannot lower everything natively still produces its
artifacts: the unlowered units route to the embedded-CPython island and
the audit stream names them. `--strict` restores the fence-hard refusal
exactly - exit 3, the PS-codes on stderr, the audit report carrying the
fence notes.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

MIXED_SCRIPT = """import sys


def helper() -> int:
    return eval("40 + 2")


def main() -> int:
    print(helper())
    return 0


sys.exit(main())
"""


def _run_cli(*args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=240,
        env=env,
    )


def _default_env() -> dict[str, str]:
    # The session runs with PYSC_STRICT=1 (the refusal tests pin the strict
    # contract); the true default compile is only visible without it.
    import os

    env = dict(os.environ)
    env.pop("PYSC_STRICT", None)
    return env


def _compile(tmp_path: Path, name: str, *flags: str) -> subprocess.CompletedProcess[str]:
    src = tmp_path / f"{name}.py"
    src.write_text(MIXED_SCRIPT, encoding="utf-8")
    return _run_cli("compile", str(src), *flags, "--emit", "ir", "-o", str(tmp_path / name), cwd=tmp_path)


def test_default_compile_of_mixed_program_succeeds(tmp_path: Path) -> None:
    src = tmp_path / "mixed.py"
    src.write_text(MIXED_SCRIPT, encoding="utf-8")
    comp = _run_cli(
        "compile", str(src), "--emit", "ir", "-o", str(tmp_path / "mixed"), cwd=tmp_path, env=_default_env()
    )
    assert comp.returncode == 0, comp.stderr
    ir = json.loads((tmp_path / "mixed").read_text(encoding="utf-8"))
    planes = ir["fallback"]["functions"]
    assert planes["helper"] == "island", "the eval caller rides the island"
    assert planes["main"] == "native", "the lowering caller stays native"
    assert ir["fences"] == []


def test_strict_restores_the_fence_refusal(tmp_path: Path) -> None:
    comp = _compile(tmp_path, "stricted", "--strict")
    assert comp.returncode == 3
    assert "PS2002" in comp.stderr
    report = json.loads((tmp_path / "stricted.report.json").read_text(encoding="utf-8"))
    assert report["outcome"] == "fences"
    assert any("eval" in note["message"] for note in report["notes"])


def test_pysc_strict_env_promotes_notes_to_errors(tmp_path: Path) -> None:
    # PYSC_STRICT is the ambient spelling of --strict: the same refusal,
    # no flag on the command line.

    src = tmp_path / "envstrict.py"
    src.write_text(MIXED_SCRIPT, encoding="utf-8")
    env = _default_env()
    env["PYSC_STRICT"] = "1"
    comp = _run_cli("compile", str(src), "--emit", "ir", "-o", str(tmp_path / "envstrict"), cwd=tmp_path, env=env)
    assert comp.returncode == 3
    assert "PS2002" in comp.stderr

    # An explicit --no-strict wins over the environment.
    comp2 = _run_cli(
        "compile",
        str(src),
        "--no-strict",
        "--emit",
        "ir",
        "-o",
        str(tmp_path / "envno"),
        cwd=tmp_path,
        env=env,
    )
    assert comp2.returncode == 0, comp2.stderr


def test_no_strict_reasks_the_island_on_strict_posture_hosts() -> None:
    import argparse

    from pyscriptc.cli._main import _apply_env_defaults, _island_fallback_default

    def args_for(strict: bool | None, strict_modules: str = "") -> argparse.Namespace:
        return argparse.Namespace(
            strict=strict,
            strict_modules=strict_modules,
            driver="zig",
            linker="zig",
            target=None,
            sanitize="",
            debug_info=False,
            embed_python=None,
            fallback=None,
            island=False,
        )

    no_strict = args_for(False)
    _apply_env_defaults(no_strict)
    assert no_strict.strict_no_explicit is True
    assert _island_fallback_default(no_strict, False, cross_target=False, unproven_island_host=True) is True
    assert _island_fallback_default(no_strict, False, cross_target=True, unproven_island_host=False) is True

    granular = args_for(None, strict_modules="prog")
    _apply_env_defaults(granular)
    assert granular.strict is False
    assert granular.strict_no_explicit is False
    assert _island_fallback_default(granular, False, cross_target=False, unproven_island_host=True) is False


def test_strict_modules_promotes_only_the_named_module(tmp_path: Path) -> None:
    # Issue #2233: the migration-funnel spelling. The eval caller islands;
    # naming the compile's own module refuses, naming any other compiles.
    comp = _compile(tmp_path, "stricted_mod", "--strict-modules", "stricted_mod")
    assert comp.returncode == 3
    assert "strict module" in comp.stderr
    report = json.loads((tmp_path / "stricted_mod.report.json").read_text(encoding="utf-8"))
    assert report["outcome"] == "fences"
    assert report["strictModules"] == ["stricted_mod"]

    comp2 = _compile(tmp_path, "tiered_mod", "--strict-modules", "some_other_module")
    assert comp2.returncode == 0, comp2.stderr
    ir = json.loads((tmp_path / "tiered_mod").read_text(encoding="utf-8"))
    assert ir["fallback"]["functions"]["helper"] == "island"


def test_strict_and_strict_modules_exclude_each_other(tmp_path: Path) -> None:
    comp = _compile(tmp_path, "both", "--strict", "--strict-modules", "both")
    assert comp.returncode != 0
    assert "exclude each other" in comp.stderr
