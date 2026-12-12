"""Exception constructors as values (issue #1750, slice 1).

A builtin exception constructor in expression position evaluates to the
record shape the raise machinery rides: the value stores in locals,
crosses function boundaries, sits in containers, and re-raises through
the reraise path with message and identity intact. The shapes slice 1
does not lower (multi-argument construction, non-scalar arguments,
keyword arguments, exception-typed fields, iteration) fence honestly.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.test_gates import compile_run, oracle, write_case


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_constructor_value_stores_and_prints(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "store.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    e = ValueError("boom")',
                "    print(str(e))",
                '    print("[" + str(ValueError()) + "]")',
                "    print(str(ValueError(42)))",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_constructor_value_raise_and_identity(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "raiseit.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    e = ValueError("x")',
                "    try:",
                "        try:",
                "            raise e",
                "        except ValueError:",
                "            raise",
                "    except ValueError as outer:",
                "        print(str(outer), outer is e)",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_exception_crosses_function_boundaries(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "factory.py",
        "\n".join(
            [
                "def make(tag: str) -> ValueError:",
                "    return ValueError(tag)",
                "",
                "def reraise(err: ValueError) -> str:",
                "    try:",
                "        raise err",
                "    except ValueError as caught:",
                "        return str(caught)",
                "",
                "def measure() -> int:",
                '    print(reraise(make("made")))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_exception_containers_index_and_raise(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "container.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    errors: list[ValueError] = [ValueError("one"), ValueError("two")]',
                "    print(str(errors[0]))",
                "    try:",
                "        raise errors[1]",
                "    except ValueError as e:",
                '        print("container", str(e))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_uncaught_value_report_names_the_message(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "uncaught.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    e = ValueError("uncaught-msg")',
                "    raise e",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 1
    assert "ValueError: uncaught-msg" in got.stderr


def test_multi_argument_construction_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "multi.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    e = ValueError("a", "b")',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode != 0
    assert "PS2003" in (got.stderr + got.stdout) or "several arguments" in got.stderr


def test_non_scalar_argument_fences(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "nonscalar.py",
        "\n".join(
            [
                "def measure() -> int:",
                "    e = ValueError([1])",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode != 0
    assert "PS2003" in (got.stderr + got.stdout) or "scalar" in got.stderr


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_iteration_over_exception_containers(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "iter.py",
        "\n".join(
            [
                "def measure() -> int:",
                '    errors: list[ValueError] = [ValueError("one"), ValueError("two")]',
                "    for err in errors:",
                '        print("iter", str(err))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_exception_typed_field_inferred_and_annotated(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "fields.py",
        "\n".join(
            [
                "class Holder:",
                "    def __init__(self, tag: str) -> None:",
                "        self.err = ValueError(tag)",
                "",
                "class Annotated:",
                "    def __init__(self) -> None:",
                '        self.err: ValueError = ValueError("ann")',
                "",
                "def measure() -> int:",
                '    h = Holder("inferred")',
                "    print(str(h.err))",
                "    a = Annotated()",
                "    print(str(a.err))",
                "    try:",
                "        raise h.err",
                "    except ValueError as e:",
                '        print("field-raise", str(e))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_user_exception_construct_raise_catch_identity(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "userexc.py",
        "\n".join(
            [
                "class MyError(Exception):",
                "    pass",
                "",
                "def measure() -> int:",
                '    e = MyError("boom")',
                "    try:",
                "        raise e",
                "    except MyError as x:",
                '        print("identity", x is e)',
                '        print("str", str(x))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_user_exception_custom_init_fields_and_chain(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "userfields.py",
        "\n".join(
            [
                "class FieldError(Exception):",
                "    def __init__(self, tag: str) -> None:",
                "        self.tag = tag",
                '        super().__init__("fe:" + tag)',
                "",
                "def measure() -> int:",
                '    f = FieldError("abc")',
                "    try:",
                "        raise f",
                "    except FieldError as y:",
                '        print("field", y.tag)',
                '        print("chained", str(y))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")


@pytest.mark.linux_container  # HEAVY=1 docker/run.sh
def test_user_exception_factory_return_and_containers(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "userfactory.py",
        "\n".join(
            [
                "class MyError(Exception):",
                "    pass",
                "",
                "def make() -> MyError:",
                '    return MyError("factory")',
                "",
                "def measure() -> int:",
                "    e = make()",
                "    try:",
                "        raise e",
                "    except MyError as x:",
                '        print("caught", str(x))',
                "    errors: list[Exception] = [e]",
                '    print("container", len(errors))',
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "measure")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "measure")
