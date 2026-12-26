"""Static `sys.platform` branches fold to the platform constant.

The platformdirs-style shim is the regression shape: its unsupported-platform
branch defines a Python fallback while the live branch imports the host API.
Lowering both sides produced colliding re-export surfaces in larger closures
(issue #2511).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.test_gates import run_cli, write_case

_BRANCH_DEFS = """
import sys

if sys.platform == "win32":

    def probe() -> str:
        return "windows"

else:

    def probe() -> str:
        return "not-windows"
"""

_PLATFORM_SHIM = """
# os.getpid stands in for the host API: os.geteuid itself is outside the
# compile-native os surface, while the branch collision this regression
# exercises is independent of which host function the live side imports.
import sys
from typing import NoReturn

if sys.platform == "win32":

    def geteuid() -> NoReturn:
        msg = "should only be used on Unix"
        raise RuntimeError(msg)

else:
    try:
        from os import getpid as geteuid
    except ImportError:
        from os import getpid as geteuid
"""


def _compile_ir(tmp_path: Path, name: str, source: str) -> dict:
    path = write_case(tmp_path, name, source)
    out = tmp_path / f"{name}.ir.json"
    got = run_cli("compile", str(path), "--skip-check", "--emit", "ir", "-o", str(out))
    assert got.returncode == 0, got.stderr
    return json.loads(out.read_text(encoding="utf-8"))


def _function_bases(ir: dict, leaf: str) -> list[str]:
    names = [str(function["name"]) for function in ir.get("functions", [])]
    return [name for name in names if re.sub(r"_\d+$", "", name).rsplit(".", 1)[-1] == leaf]


def test_sys_platform_branch_keeps_only_the_live_definition(tmp_path: Path) -> None:
    ir = _compile_ir(tmp_path, "branch_defs.py", _BRANCH_DEFS)
    assert len(_function_bases(ir, "probe")) == 1


def test_platformdirs_shim_does_not_duplicate_geteuid(tmp_path: Path) -> None:
    ir = _compile_ir(tmp_path, "platform_shim.py", _PLATFORM_SHIM)
    assert len(_function_bases(ir, "geteuid")) <= 1
