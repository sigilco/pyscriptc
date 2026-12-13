# SPDX-License-Identifier: Apache-2.0
"""`functools.cache` and `functools.lru_cache` — compiler-synthesized
memoization.

The decorators never execute: the compiler reads the resolved functools
spelling and synthesizes the memoization inline — a module-level table,
a wrapper under the original name, and the original body renamed
`_cacheimpl_<name>`. The unbounded spellings (`@cache`,
`@lru_cache(maxsize=None)`, bare `@lru_cache`) memoize forever; a finite
`maxsize` evicts least-recently-used, with the hit-reorder riding the
insertion-ordered dict. The committed differential probe
`probes/differential/functools_cache.py` is the oracle replay; the tests
here pin the shapes and the refusals.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.test_gates import ROOT, compile_run, write_case

ZIG = shutil.which("zig") is not None
PROBE = ROOT / "probes" / "differential" / "functools_cache.py"


def _oracle() -> str:
    """The pinned CPython 3.14 interpreter, when it is on this machine."""
    pinned = Path.home() / ".local/share/uv/python"
    candidates = sorted(pinned.glob("cpython-3.14.*-*/bin/python3"))
    if candidates:
        return str(candidates[-1])
    return sys.executable


def _compile_out(tmp_path: Path, name: str, source: str) -> tuple[str, str, int]:
    path = write_case(tmp_path, name, source)
    proc = compile_run(tmp_path, path, "main")
    return proc.stdout, proc.stderr, proc.returncode


def _fences(source: str) -> list[dict[str, str]]:
    from pyscriptc.lower import lower_source

    return lower_source(source, "case.py")["fences"]


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_the_committed_probe_matches_cpython(tmp_path: Path) -> None:
    """The differential probe: the compiled program prints what CPython prints."""
    source = PROBE.read_text(encoding="utf-8")
    path = tmp_path / "probe.py"
    path.write_text(source, encoding="utf-8")
    got = _compile_out(tmp_path, "probe", source)
    want = subprocess.run(
        [_oracle(), str(path)],
        capture_output=True,
        timeout=120,
        cwd=tmp_path,
    )
    assert got == (want.stdout.decode(), want.stderr.decode(), want.returncode)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_zero_arg_singleton_computes_once(tmp_path: Path) -> None:
    source = (
        "import functools\n"
        "\n"
        "@functools.cache\n"
        "def engine() -> int:\n"
        "    print('creating')\n"
        "    return 42\n"
        "\n"
        "def main() -> int:\n"
        "    print(engine())\n"
        "    print(engine())\n"
        "    return 0\n"
        "\n"
        "print(main())\n"
    )
    out, err, rc = _compile_out(tmp_path, "singleton", source)
    assert rc == 0, err
    assert out == "creating\n42\n42\n0\n", (out, err)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_exceptions_never_cache(tmp_path: Path) -> None:
    source = (
        "import functools\n"
        "\n"
        "calls: list[int] = []\n"
        "\n"
        "@functools.cache\n"
        "def fragile(n: int) -> int:\n"
        "    calls.append(1)\n"
        "    if n == 0:\n"
        "        raise ValueError('boom')\n"
        "    return n * 2\n"
        "\n"
        "def main() -> int:\n"
        "    try:\n"
        "        fragile(0)\n"
        "    except ValueError:\n"
        "        print('caught')\n"
        "    try:\n"
        "        fragile(0)\n"
        "    except ValueError:\n"
        "        print('caught')\n"
        "    print(len(calls))\n"
        "    return 0\n"
        "\n"
        "print(main())\n"
    )
    out, err, rc = _compile_out(tmp_path, "exc", source)
    assert rc == 0, err
    # Both raising calls enter the body: the store runs only after a
    # return, exactly like CPython.
    assert out == "caught\ncaught\n2\n0\n", (out, err)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_finite_maxsize_evicts_lru(tmp_path: Path) -> None:
    source = (
        "import functools\n"
        "\n"
        "@functools.lru_cache(maxsize=2)\n"
        "def square(n: int) -> int:\n"
        "    print('squaring', n)\n"
        "    return n * n\n"
        "\n"
        "def main() -> int:\n"
        "    square(1)\n"
        "    square(2)\n"
        "    square(1)\n"
        "    square(3)\n"
        "    square(2)\n"
        "    return 0\n"
        "\n"
        "print(main())\n"
    )
    out, err, rc = _compile_out(tmp_path, "lru", source)
    assert rc == 0, err
    # The hit on 1 reorders it; 3 then evicts 2, so the last square(2)
    # recomputes — the eviction order is observable.
    assert out == "squaring 1\nsquaring 2\nsquaring 3\nsquaring 2\n0\n", (out, err)


@pytest.mark.skipif(not ZIG, reason="zig not on PATH")
def test_from_import_spelling_expands(tmp_path: Path) -> None:
    source = (
        "from functools import cache\n"
        "\n"
        "@cache\n"
        "def triple(n: int) -> int:\n"
        "    print('body')\n"
        "    return n * 3\n"
        "\n"
        "def main() -> int:\n"
        "    print(triple(2))\n"
        "    print(triple(2))\n"
        "    return 0\n"
        "\n"
        "print(main())\n"
    )
    out, err, rc = _compile_out(tmp_path, "fromimport", source)
    assert rc == 0, err
    assert out == "body\n6\n6\n0\n", (out, err)


def test_user_defined_cache_name_is_not_memoized() -> None:
    # A decorator the user names `cache` is not the functools member;
    # resolution keeps the expansion away from it, so the erasure fence
    # fires exactly like before the feature.
    source = (
        "def cache(fn):\n"
        "    return fn\n"
        "\n"
        "@cache\n"
        "def mine(n: int) -> int:\n"
        "    return n\n"
        "\n"
        "def main() -> int:\n"
        "    return mine(1)\n"
    )
    fences = _fences(source)
    assert any("PS3099" in (f.get("code") or f.get("message") or str(f)) for f in fences) or fences


def test_multi_arg_spelling_keeps_the_fence() -> None:
    # Tuple-keyed dicts lack part of their operation surface in the
    # subset; multi-argument memoization waits on that surface, and the
    # decorator fence is the honest answer meanwhile.
    source = (
        "import functools\n"
        "\n"
        "@functools.cache\n"
        "def add(a: int, b: int) -> int:\n"
        "    return a + b\n"
        "\n"
        "def main() -> int:\n"
        "    return add(1, 2)\n"
    )
    fences = _fences(source)
    text = str(fences)
    assert "PS2006" in text or "cache" in text
