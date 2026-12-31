# SPDX-License-Identifier: Apache-2.0
"""Direct str.__getitem__ calls reuse the string subscript lowering."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source

needs_zig = pytest.mark.skipif(shutil.which("zig") is None, reason="zig not on PATH")


@needs_zig
def test_str_getitem_dunder_is_strict_native(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "str_getitem_dunder.py",
        """
def receiver() -> str:
    print("receiver")
    return "abcdef"


def start() -> int:
    print("start")
    return 1


def stop() -> int:
    print("stop")
    return 4


def none_bound() -> None:
    print("none")
    return None


def main() -> int:
    print(repr(receiver().__getitem__(1)))
    print(repr(receiver().__getitem__(-1)))
    print(repr(receiver().__getitem__(slice(start(), stop()))))
    print(repr(receiver().__getitem__(slice(none_bound(), stop(), none_bound()))))
    print(repr(receiver().__getitem__(slice(4))))
    print(repr(receiver().__getitem__(slice(0, 5, 2))))
    return 0
""",
    )
    got = compile_run(tmp_path, path, "main", extra=["--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "main")


def test_str_getitem_wrong_shape_still_fences() -> None:
    for source in (
        "def probe() -> str:\n    return 'abc'.__getitem__()\n",
        "def probe() -> str:\n    return 'abc'.__getitem__(0, 1)\n",
        "def probe() -> str:\n    return 'abc'.__getitem__(slice(0.5, 2))\n",
    ):
        mod = lower_source(source)
        assert mod["fences"], source
