"""`os.environ.copy()` / `.items()` / `dict(os.environ)` materialize the snapshot (issue #1819)."""

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case


def test_environ_copy_byte_exact(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    os.environ["ZZTEST"] = "hello"\n'
        "    snap = os.environ.copy()\n"
        '    print(snap["ZZTEST"])\n'
        '    print("ZZTEST" in snap)\n'
        '    snap["ZZTEST"] = "mutated"\n'
        '    print(os.environ["ZZTEST"])\n'
        '    print(snap["ZZTEST"])\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert "PS2001" not in got.stderr and "PS2002" not in got.stderr, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_environ_items_iteration_byte_exact(tmp_path: Path) -> None:
    """The bedrock_adapter shape: tuple-unpacked iteration with a startswith filter."""
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    os.environ["ZZA_ONE"] = "1"\n'
        '    os.environ["ZZA_TWO"] = "2"\n'
        "    hits: list[str] = []\n"
        "    for k, v in os.environ.items():\n"
        '        if k.startswith("ZZA_"):\n'
        "            hits.append(k + v)\n"
        "    print(sorted(hits))\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_dict_of_environ_byte_exact(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    os.environ["ZZTEST"] = "hello"\n'
        "    d = dict(os.environ)\n"
        '    print(d.get("ZZTEST"))\n'
        '    print(isinstance(d["ZZTEST"], str))\n'
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_environ_copy_args_fence(tmp_path: Path) -> None:
    source = "import os\n\ndef probe() -> int:\n    print(os.environ.copy(1))\n    return 0\n"
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe", extra=["--skip-check"])
    assert got.returncode != 0
    assert "PS2003" in got.stderr


def test_environ_keys_sorted_byte_exact(tmp_path: Path) -> None:
    """The env_report corpus shape: sorted(os.environ.keys()) with a prefix filter."""
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    os.environ["ZZK_ONE"] = "1"\n'
        '    os.environ["ZZK_TWO"] = "2"\n'
        "    names: list[str] = sorted(os.environ.keys())\n"
        "    hits: list[str] = []\n"
        "    for name in names:\n"
        '        if name.startswith("ZZK_"):\n'
        "            hits.append(name)\n"
        "    print(hits)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout


def test_environ_values_byte_exact(tmp_path: Path) -> None:
    source = (
        "import os\n"
        "\n"
        "def probe() -> int:\n"
        '    os.environ["ZZV_KEY"] = "zzval"\n'
        "    count = 0\n"
        "    for val in os.environ.values():\n"
        '        if val == "zzval":\n'
        "            count = count + 1\n"
        "    print(count)\n"
        "    return 0\n"
    )
    case = write_case(tmp_path, "case.py", source)
    got = compile_run(tmp_path, case, "probe")
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(case, "probe"), got.stdout
