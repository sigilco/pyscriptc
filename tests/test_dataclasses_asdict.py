"""`dataclasses.asdict(obj)` lowers to the statically unrolled field dict."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, run_cli, write_case


def test_asdict_scalar_fields_byte_exact(tmp_path: Path) -> None:
    source = (
        "from dataclasses import dataclass, asdict\n"
        "\n"
        "@dataclass(frozen=True)\n"
        "class Point:\n"
        "    x: int\n"
        "    y: int\n"
        "    name: str\n"
        "\n"
        "def probe() -> int:\n"
        '    d = asdict(Point(1, 2, "origin"))\n'
        "    print(d)\n"
        "    print(sorted(d.keys()))\n"
        '    print(d["x"], d["name"])\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_asdict_nested_dataclass_byte_exact(tmp_path: Path) -> None:
    source = (
        "from dataclasses import dataclass, asdict\n"
        "\n"
        "@dataclass(frozen=True)\n"
        "class Inner:\n"
        "    label: str\n"
        "    score: float\n"
        "\n"
        "@dataclass(frozen=True)\n"
        "class Outer:\n"
        "    x: int\n"
        "    inner: Inner\n"
        "    deep: Inner\n"
        "\n"
        "def probe() -> int:\n"
        '    d = asdict(Outer(1, Inner("a", 0.5), Inner("b", 1.25)))\n'
        "    print(d)\n"
        '    print(d["inner"])\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_asdict_scalar_containers_byte_exact(tmp_path: Path) -> None:
    source = (
        "from dataclasses import dataclass, asdict\n"
        "\n"
        "@dataclass(frozen=True)\n"
        "class Pack:\n"
        "    tags: list[str]\n"
        "    weights: dict[str, int]\n"
        "    nums: list[int]\n"
        "    ok: bool\n"
        "    ratio: float\n"
        "\n"
        "def probe() -> int:\n"
        '    d = asdict(Pack(["x", "y"], {"k": 7}, [1, 2, 3], True, 0.5))\n'
        "    print(d)\n"
        "    print(sorted(d.keys()))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_asdict_rejects_a_non_dataclass(tmp_path: Path) -> None:
    source = (
        "from dataclasses import asdict\n"
        "\n"
        "class Plain:\n"
        "    x: int\n"
        "\n"
        "def probe() -> int:\n"
        "    print(asdict(Plain()))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = run_cli("compile", str(case), "--skip-check", "--emit", "llvm", "-o", str(tmp_path / "out.ll"))
    assert got.returncode == 3, got.stderr
    assert "dataclasses.asdict needs a dataclass instance" in got.stderr
