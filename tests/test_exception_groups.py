"""ExceptionGroup construction and catching (issue #1750, slice 3).

`ExceptionGroup(msg, errs)` is the constructor two-argument special case:
the sub-exception list rides the excmake payload, the runtime copies it
into the record, and the value stores, re-raises and catches whole. The
isa walk takes the diamond MRO turn — `except Exception` and
`except BaseExceptionGroup` both match an ExceptionGroup, while a pure
BaseExceptionGroup stays outside Exception. `except*` and the
`.exceptions` attribute are separate followups.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_group_str_and_catch(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "group.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    errs: list[Exception] = [ValueError("a"), TypeError("b")]',
                '    eg = ExceptionGroup("multi", errs)',
                "    print(str(eg))",
                "    try:",
                "        raise eg",
                "    except Exception as caught:",
                '        print("caught:", str(caught))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_group_catch_shapes_and_identity(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "shapes.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    errs: list[Exception] = [ValueError("a")]',
                '    eg = ExceptionGroup("multi", errs)',
                "    try:",
                "        raise eg",
                "    except ExceptionGroup as byname:",
                '        print("by-name:", str(byname))',
                "    try:",
                "        raise eg",
                "    except BaseExceptionGroup as bybase:",
                '        print("by-base:", str(bybase))',
                "    try:",
                "        try:",
                "            raise eg",
                "        except Exception as inner:",
                "            raise inner",
                "    except Exception as outer:",
                '        print("identity:", outer is eg)',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_group_empty_list_is_value_error(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "empty.py",
        "\n".join(
            [
                "def measure() -> int:",
                "    empty: list[Exception] = []",
                "    try:",
                '        ExceptionGroup("empty", empty)',
                '        print("no raise")',
                "    except ValueError as e:",
                '        print("VE:", str(e))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_group_mutation_does_not_reach_in(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "mutation.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    errs: list[Exception] = [ValueError("a")]',
                '    eg = ExceptionGroup("multi", errs)',
                '    errs.append(TypeError("late"))',
                "    print(str(eg))",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


def test_group_requires_two_arguments() -> None:
    mod = lower_source(
        """
def probe() -> int:
    eg = ExceptionGroup("x")
    return 0
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"
    assert "a message and a list of exceptions" in mod["fences"][0]["message"]


def test_group_requires_exception_list() -> None:
    mod = lower_source(
        """
def probe() -> int:
    xs: list[int] = [1]
    eg = ExceptionGroup("x", xs)
    return 0
"""
    )
    assert len(mod["fences"]) == 1
    assert mod["fences"][0]["code"] == "PS2003"
    assert "a list of exceptions" in mod["fences"][0]["message"]


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_group_exceptions_attribute(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "excitems.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    errs: list[Exception] = [ValueError("a"), TypeError("b")]',
                "    try:",
                '        raise ExceptionGroup("multi", errs)',
                "    except ExceptionGroup as eg:",
                "        items = eg.exceptions",
                "        print(len(items))",
                "        print(items[0] is errs[0])",
                "        for item in items:",
                "            print(str(item))",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")
