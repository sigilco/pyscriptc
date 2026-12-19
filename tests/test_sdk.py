"""The SDK is the rustc layer: build/run/check/verify/audit as library
functions over the same driver the CLI spells, with the strictness keywords
as the API-first surface."""

import json
from pathlib import Path

import pytest

from pyscriptc.sdk import audit, build, check, run, run_subprocess, verify

NATIVE_SOURCE = """\
import json

def main() -> None:
    doc: dict[str, int] = {"a": 1, "b": 2}
    print(json.dumps(doc))

main()
"""

ISLAND_SOURCE = """\
import os

def main() -> None:
    for entry in os.scandir("."):
        print(entry.name)

main()
"""


@pytest.fixture()
def native_prog(tmp_path: Path) -> Path:
    source = tmp_path / "prog.py"
    source.write_text(NATIVE_SOURCE)
    return source


@pytest.fixture()
def island_prog(tmp_path: Path) -> Path:
    source = tmp_path / "prog.py"
    source.write_text(ISLAND_SOURCE)
    return source


def test_build_native(native_prog: Path, tmp_path: Path) -> None:
    result = build(native_prog, output=tmp_path / "out", emit="obj")
    assert result.ok
    assert result.returncode == 0
    assert result.outcome == "native"
    assert result.artifact is not None
    assert not result.requires_libpython


def test_build_island_reports_notes(island_prog: Path, tmp_path: Path) -> None:
    # strict=False explicitly: the test session runs under ambient PYSC_STRICT,
    # and the explicit spelling is what wins over it.
    result = build(island_prog, output=tmp_path / "out", emit="obj", strict=False)
    assert result.ok
    assert result.requires_libpython
    assert result.notes, "the audit stream must name the island units"


def test_build_strict_refuses(island_prog: Path, tmp_path: Path) -> None:
    result = build(island_prog, output=tmp_path / "out", emit="obj", strict=True)
    assert not result.ok
    assert result.returncode == 3
    assert result.outcome == "fences"


def test_build_default_compiles_what_strict_refuses(island_prog: Path, tmp_path: Path) -> None:
    strict = build(island_prog, output=tmp_path / "a", emit="obj", strict=True)
    default = build(island_prog, output=tmp_path / "b", emit="obj", strict=False)
    assert not strict.ok
    assert default.ok


def test_run_executes_the_program(native_prog: Path) -> None:
    result = run(native_prog)
    assert result.returncode == 0
    assert json.loads(result.stdout.strip()) == {"a": 1, "b": 2}


def test_run_passes_program_argv(native_prog: Path, tmp_path: Path) -> None:
    echo = tmp_path / "echo.py"
    echo.write_text("import sys\nprint(sys.argv[1])\n")
    result = run(echo, args=["marker-token"])
    assert result.returncode == 0
    assert result.stdout.strip() == "marker-token"


def test_run_failure_reports_returncode(tmp_path: Path) -> None:
    boom = tmp_path / "boom.py"
    boom.write_text("import sys\nprint('partial')\nsys.exit(2)\n")
    result = run(boom)
    assert result.returncode == 2
    assert "partial" in result.stdout


def test_verify_byte_identical(native_prog: Path) -> None:
    result = verify(native_prog)
    assert result.ok
    assert result.verdict == "pass"
    assert result.report["schemaVersion"] == 1


def test_audit_is_the_coverage_report(native_prog: Path) -> None:
    # the consolidated envelope (#2280): the coverage section IS the v0 report
    envelope = audit(native_prog, sections=["coverage"])
    report = envelope["coverage"]
    assert report["schemaVersion"] == 3
    assert isinstance(report["summary"], dict)
    assert isinstance(report["fences"], list)


def test_run_subprocess_out_of_process(native_prog: Path) -> None:
    proc = run_subprocess(native_prog)
    assert proc.returncode == 0
    assert json.loads(proc.stdout.strip()) == {"a": 1, "b": 2}


def test_strict_modules_refuses_the_named_module(island_prog: Path, tmp_path: Path) -> None:
    # The program's own module is its file stem; naming it makes the strictness
    # bite exactly where the fence lives.
    refused = build(island_prog, output=tmp_path / "a", emit="obj", strict_modules=["prog"])
    assert not refused.ok
    assert refused.returncode == 3
    clean = build(island_prog, output=tmp_path / "b", emit="obj", strict_modules=["someone_else"], strict=False)
    assert clean.ok


def test_check_native_verdict(native_prog: Path, tmp_path: Path) -> None:
    result = check(native_prog)
    assert result.ok
    assert result.returncode == 0
    assert result.outcome == "native"
    # the verdict is the output: nothing lands next to the source, because
    # the report rides the sdk-controlled tempdir and no artifact is emitted
    assert [path.name for path in tmp_path.iterdir()] == ["prog.py"]


def test_check_island_strict_fences(island_prog: Path) -> None:
    result = check(island_prog, strict=True)
    assert not result.ok
    assert result.returncode == 3
    assert result.outcome == "fences"
    assert result.fences


def test_check_lenient_mixed(island_prog: Path) -> None:
    result = check(island_prog, strict=False)
    assert result.ok
    assert result.outcome in {"mixed", "island", "native"}

def test_audit_sections_match_the_command_envelope(tmp_path: Path) -> None:
    """The SDK audit is the command's composition: same keys, one envelope."""
    source = tmp_path / "prog.py"
    source.write_text(NATIVE_SOURCE)
    envelope = audit(source, sections=["config"])
    assert sorted(envelope) == ["config"]
    assert "typing" in envelope["config"]


def test_reduce_minimizes_through_the_sdk(tmp_path: Path) -> None:
    from pyscriptc.sdk import reduce

    source = tmp_path / "crashy.py"
    source.write_text("x = 1\nprint(x)\nraise ValueError(\"boom\")\n")
    result = reduce(source)
    assert result.source != ""

