"""`dataclasses.replace(obj, **changes)` lowers to the constructor spelled positionally (issue #1819)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_replace_single_change_byte_exact(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Point:\n"
        "    x: int\n"
        "    y: int\n"
        "\n"
        "def probe() -> int:\n"
        "    p = Point(1, 2)\n"
        "    q = dataclasses.replace(p, y=5)\n"
        "    print(q)\n"
        "    print(p)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_replace_many_changes_and_defaults_byte_exact(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Point:\n"
        "    x: int\n"
        "    y: int = 10\n"
        "\n"
        "def probe() -> int:\n"
        "    p = Point(1, 2)\n"
        "    q = dataclasses.replace(p, x=7, y=8)\n"
        "    print(q)\n"
        "    r = dataclasses.replace(q)\n"
        "    print(r)\n"
        "    print(r is q)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_replace_shares_the_unswapped_fields_byte_exact(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Rec:\n"
        "    name: str\n"
        "    tags: list[str] = dataclasses.field(default_factory=list)\n"
        "\n"
        "def probe() -> int:\n"
        '    rec = Rec("a")\n'
        '    rec.tags.append("t")\n'
        "    rec2 = dataclasses.replace(rec)\n"
        "    print(rec2.tags)\n"
        "    print(rec2.tags is rec.tags)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_replace_unknown_field_fences(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Point:\n"
        "    x: int\n"
        "\n"
        "def probe() -> int:\n"
        "    p = Point(1)\n"
        "    q = dataclasses.replace(p, z=5)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "PS2002" in got.stderr


def test_replace_init_false_field_fences(tmp_path: Path) -> None:
    source = (
        "import dataclasses\n"
        "\n"
        "@dataclasses.dataclass\n"
        "class Point:\n"
        "    x: int\n"
        "    stamp: int = dataclasses.field(default=0, init=False)\n"
        "\n"
        "def probe() -> int:\n"
        "    p = Point(1)\n"
        "    q = dataclasses.replace(p, stamp=5)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "PS2002" in got.stderr

def test_replace_from_import_byte_exact(tmp_path: Path) -> None:
    """`from dataclasses import replace` binds through member_callable the same
    as the module-attribute spelling (the hermes census shape)."""
    source = (
        "from dataclasses import dataclass, replace\n"
        "\n"
        "@dataclass\n"
        "class Point:\n"
        "    x: int\n"
        "    y: str\n"
        "\n"
        "def probe() -> int:\n"
        "    p = Point(1, \"a\")\n"
        "    q = replace(p, x=2)\n"
        "    print(q)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout

