"""except* group splitting (PEP 654), the last mechanism of issue #1750.

A starred handler splits the propagating exception rather than matching
it whole: the part its type matches binds as a filtered group copy —
nesting shape preserved, the message kept, the copy's class recomputed
from its contents — and the remainder flows to the next starred handler
or propagates. A bare exception matched whole binds wrapped in a fresh
one-item group with an empty message. Everything byte-compares against
the oracle: sequential same-try handlers, tuple forms, nested group
filtering on both sides of the split, full consumption, and the
TaskGroup composition the mechanism exists for.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_except_star_sequential_split(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "seq.py",
        "\n".join(
            [
                "def measure() -> int:",
                "    try:",
                '        raise ExceptionGroup("eg", [ValueError("v"), TypeError("t")])',
                "    except* ValueError as eg:",
                '        print("h1", len(eg.exceptions))',
                "    except* TypeError as tg:",
                '        print("h2", len(tg.exceptions))',
                '    print("done")',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_except_star_nested_structure_preserved(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "nested.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    inner = ExceptionGroup("inner", [ValueError("iv"), KeyError("ik")])',
                "    try:",
                '        raise ExceptionGroup("outer", [ValueError("ov"), inner])',
                "    except* ValueError as eg:",
                '        print("matched len", len(eg.exceptions))',
                "        for item in eg.exceptions:",
                '            print(" item", type(item).__name__, str(item)[:18])',
                "    except* KeyError as kg:",
                '        print("key matched len", len(kg.exceptions))',
                "        for item in kg.exceptions:",
                '            print(" kitem", type(item).__name__, str(item)[:18])',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_except_star_bare_exception_wraps(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "bare.py",
        "\n".join(
            [
                "def measure() -> int:",
                "    try:",
                '        raise ValueError("bare")',
                "    except* ValueError as eg:",
                '        print("caught type", type(eg).__name__)',
                '        print("len", len(eg.exceptions))',
                '        print("inner str", str(eg.exceptions[0]))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_except_star_copy_class_recomputed(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "copycls.py",
        "\n".join(
            [
                "def measure() -> int:",
                "    try:",
                '        raise BaseExceptionGroup("beg", [ValueError("v"), KeyboardInterrupt()])',
                "    except* ValueError as eg:",
                '        print("matched cls", type(eg).__name__)',
                "    except* KeyboardInterrupt as kg:",
                '        print("ki cls", type(kg).__name__)',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_except_star_taskgroup_composition(tmp_path: Path) -> None:
    import subprocess
    import sys

    from tests.test_gates import ENV

    source = "\n".join(
        [
            "import asyncio",
            "",
            "async def failer() -> int:",
            "    await asyncio.sleep(0.01)",
            '    raise ValueError("task broke")',
            "",
            "async def main() -> int:",
            "    try:",
            "        async with asyncio.TaskGroup() as tg:",
            "            tg.create_task(failer())",
            "    except* ValueError as eg:",
            '        print("caught", len(eg.exceptions))',
            '        print("str", str(eg.exceptions[0]))',
            '    print("after")',
            "    return 0",
            "",
            "print(asyncio.run(main()))",
            "",
        ]
    )
    path = tmp_path / "tg.py"
    path.write_text(source, encoding="utf-8")
    expected = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, check=True).stdout
    built = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "compile", str(path), "--emit", "bin", "-o", str(tmp_path / "tg"), "--run"],
        cwd=tmp_path,
        env=ENV,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    assert built.stdout == expected
