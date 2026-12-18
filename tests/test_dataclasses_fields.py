"""`dataclasses.fields` answers the synthetic Field records of a static class (issue #1819)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

CASE = (
    "import dataclasses\n"
    "\n"
    "@dataclasses.dataclass\n"
    "class Row:\n"
    "    a: int\n"
    "    b: str\n"
    "    c: int = dataclasses.field(default=0, init=False)\n"
    "\n"
    "def probe() -> int:\n"
    "    for f in dataclasses.fields(Row):\n"
    "        print(f.name, f.init)\n"
    "    return 0\n"
)


def test_fields_iteration_byte_exact(tmp_path: Path) -> None:
    case = write_case(tmp_path, "case.py", CASE)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr and "PS2002" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_fields_instance_and_comprehensions_byte_exact(tmp_path: Path) -> None:
    """The hermes shapes: the instance spelling, the name comprehension,
    the set-difference membership audit."""
    source = (
        "import dataclasses\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Row:\n"
        "    a: int\n"
        "    c: int = dataclasses.field(default=0, init=False)\n"
        "\n"
        "def probe() -> int:\n"
        "    r = Row(1)\n"
        "    print([f.name for f in dataclasses.fields(r)])\n"
        "    print(sorted({\"zz\"} - {f.name for f in dataclasses.fields(Row)}))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_fields_from_import_byte_exact(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "from dataclasses import fields\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Row:\n"
        "    a: int\n"
        "\n"
        "def probe() -> int:\n"
        "    print([f.name for f in fields(Row)])\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS1106" not in got.stderr and "PS2001" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_fields_of_non_dataclass_fences(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "\n"
        "class Plain:\n"
        "    def __init__(self) -> None:\n"
        "        self.a: int = 1\n"
        "\n"
        "def probe() -> int:\n"
        "    print(dataclasses.fields(Plain))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "not a dataclass" in got.stderr
