"""The envelope schema gate (issue #2277).

Every machine-readable surface the CLI emits validates against the schema
documents of schema/. The test runs the real commands over tiny fixture
programs and validates the outputs with scripts/validate_schema.py - a
report shape that moves without its schema fails here, which is the
anti-drift discipline of one-schema-two-surfaces. The validator itself is
mutation-tested: a gate that cannot fail is not a gate.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import validate_schema  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schema"

SAMPLE = """\
import os


def main() -> None:
    print(os.getcwd())


main()
"""

ISLANDED = """\
import xml.etree.ElementTree as ET


def main() -> None:
    tree = ET.fromstring("<a><b>1</b></a>")
    print(tree.tag)


main()
"""


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pyscriptc", *args],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def _validate(schema_file: str, document: object, defname: str | None = None) -> list[str]:
    schema_path = SCHEMA / schema_file
    schema = json.loads(schema_path.read_text())
    node = schema["$defs"][defname] if defname else schema
    errors: list[str] = []
    validate_schema.validate(document, node, schema, schema_path.resolve(), {}, "$", errors)
    return errors


@pytest.fixture()
def sample_tree(tmp_path: Path) -> Path:
    target = tmp_path / "sample.py"
    target.write_text(SAMPLE)
    return target


def test_coverage_report_validates(sample_tree: Path) -> None:
    proc = _run_cli("coverage", str(sample_tree), "--json")
    assert proc.returncode == 0, proc.stderr[-400:]
    errors = _validate("analysis-reports.schema.json", json.loads(proc.stdout), "coverageReport")
    assert not errors, errors


def test_assess_report_validates(sample_tree: Path) -> None:
    proc = _run_cli("assess", str(sample_tree), "--json")
    assert proc.returncode == 0, proc.stderr[-400:]
    errors = _validate("analysis-reports.schema.json", json.loads(proc.stdout), "assessReport")
    assert not errors, errors


def test_imports_report_validates(sample_tree: Path) -> None:
    proc = _run_cli("imports", str(sample_tree), "--json")
    assert proc.returncode == 0, proc.stderr[-400:]
    errors = _validate("analysis-reports.schema.json", json.loads(proc.stdout), "importsReport")
    assert not errors, errors


def test_config_report_validates(sample_tree: Path) -> None:
    proc = _run_cli("config", str(sample_tree), "--json")
    assert proc.returncode == 0, proc.stderr[-400:]
    errors = _validate("analysis-reports.schema.json", json.loads(proc.stdout), "configReport")
    assert not errors, errors


def test_compile_report_validates(sample_tree: Path, tmp_path: Path) -> None:
    artifact = tmp_path / "sample_bin"
    proc = _run_cli("compile", str(sample_tree), "-o", str(artifact), "--emit", "obj")
    assert proc.returncode == 0, proc.stderr[-400:]
    report = json.loads(Path(str(artifact) + ".report.json").read_text())
    errors = _validate("compile-report.schema.json", report)
    assert not errors, errors


def test_compile_report_of_an_islanded_program_validates(tmp_path: Path) -> None:
    target = tmp_path / "islanded.py"
    target.write_text(ISLANDED)
    artifact = tmp_path / "islanded_bin"
    proc = _run_cli("compile", str(target), "-o", str(artifact), "--emit", "obj")
    assert proc.returncode == 0, proc.stderr[-400:]
    report = json.loads(Path(str(artifact) + ".report.json").read_text())
    errors = _validate("compile-report.schema.json", report)
    assert not errors, errors


def test_the_validator_itself_catches_drift() -> None:
    """The mutation gate: a schema validator that cannot fail is not a gate.
    Each corrupted document must produce at least one violation."""
    schema_path = SCHEMA / "diagnostic.schema.json"
    schema = json.loads(schema_path.read_text())
    note_schema = schema["$defs"]["note"]

    def errors_of(document: object) -> list[str]:
        errors: list[str] = []
        validate_schema.validate(document, note_schema, schema, schema_path.resolve(), {}, "$", errors)
        return errors

    assert errors_of({"kind": "fence", "severity": "catastrophic", "message": "x"})
    assert errors_of({"kind": "fence", "code": "XX1", "severity": "note", "message": "x"})
    assert errors_of({"kind": "fence"})
    assert not errors_of({"kind": "plane", "severity": "note", "message": "m", "unit": "f", "plane": "island"})


def test_sdk_types_are_current() -> None:
    """The second surface of the one-schema discipline: the generated SDK
    types regenerate byte-identical, or the schema moved without them."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import gen_sdk_types

    generated = gen_sdk_types.generate()
    current = (ROOT / "src" / "pyscriptc" / "sdk_types.py").read_text()
    assert generated == current, (
        "src/pyscriptc/sdk_types.py is stale - regenerate with uv run python scripts/gen_sdk_types.py"
    )
