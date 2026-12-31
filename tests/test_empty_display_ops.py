"""Type-independent uses of literal empty container displays."""

from __future__ import annotations

from pathlib import Path

from tests.test_gates import compile_run, oracle, write_case

from pyscriptc.lower import lower_source


def test_empty_display_ops_match_cpython(tmp_path: Path) -> None:
    path = write_case(
        tmp_path,
        "empty_ops.py",
        "\n".join(
            [
                "def run() -> int:",
                "    print(bool([]), bool({}))",
                "    print(not [], not {})",
                "    print(len([]), len({}))",
                "    print(str([]), str({}))",
                "    print(repr([]), repr({}))",
                "    print([], {})",
                "    print([] is [], [] is not [], {} is {}, {} is not {})",
                "    print([] is {}, [] is not {})",
                "    return 0",
                "",
            ]
        ),
    )
    got = compile_run(tmp_path, path, "run", extra=["--skip-check", "--strict"])
    assert got.returncode == 0, got.stderr
    assert got.stdout == oracle(path, "run")


def test_empty_display_ops_have_no_fences() -> None:
    mod = lower_source("def probe() -> int:\n    return len([]) + len({})\n")
    assert mod["fences"] == []

    mod = lower_source("def probe() -> bool:\n    return bool([]) or bool({})\n")
    assert mod["fences"] == []

    mod = lower_source("def probe() -> bool:\n    return [] is not []\n")
    assert mod["fences"] == []


def test_nullary_constructors_keep_their_annotation_fence() -> None:
    mod = lower_source("def probe() -> int:\n    return len(list())\n")
    assert mod["fences"]
    assert "an empty list() needs the type" in mod["fences"][0]["message"]
