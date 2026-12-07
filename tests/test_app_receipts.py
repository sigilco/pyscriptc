# SPDX-License-Identifier: Apache-2.0
"""The application receipt harness: manifest, schema, classification and one real run.

Most tests replace the compile step with a script artifact, so every
failure kind is exercised without a C toolchain. The last one compiles the
committed smoke scenario for real.

Design doc: .agents/docs/benchmarks/app-receipts.md
"""

from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from benchmarks.app_receipts import harness, measure  # noqa: E402
from benchmarks.app_receipts.dependencies import DependencyError, LockedSiteDirectory  # noqa: E402
from benchmarks.app_receipts.execute import Completed, ExecutionError, Sandbox, run_process  # noqa: E402
from benchmarks.app_receipts.harness import Extensions, InvalidReceipt, measure_scenario, write_receipt  # noqa: E402
from benchmarks.app_receipts.manifest import ManifestError, load_scenario  # noqa: E402
from benchmarks.app_receipts.run import default_scenarios, main  # noqa: E402
from benchmarks.app_receipts.schema import validate  # noqa: E402
from benchmarks.receipts.oracle import resolve_oracle  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the harness runs POSIX processes")

PROGRAM = 'import sys\n\nprint("hello", open("name.txt").read())\nsys.stderr.write("done\\n")\nsys.exit(2)\n'

MANIFEST = """\
schema = 1
name = "tiny"
source = "src"
entry = "main.py"
iterations = 3
timeout = 20

[inputs]
files = ["name.txt"]

[expected]
stdout = "stdout"
stderr = "stderr"
exit_code = 2

[[variants]]
name = "one"
"""

PLANE_MAP = {
    "moduleTopLevel": "native",
    "functions": {"main": "native", "route": "island"},
    "classes": {"Config": "native"},
    "demotedBy": {"route": "marked @island"},
}


def make_scenario(root: Path, manifest: str = MANIFEST, program: str = PROGRAM) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text(program, encoding="utf-8")
    (root / "name.txt").write_text("world", encoding="utf-8")
    (root / "stdout").write_bytes(b"hello world\n")
    (root / "stderr").write_bytes(b"done\n")
    (root / "scenario.toml").write_text(manifest, encoding="utf-8")
    return root


def fake_compile(monkeypatch: pytest.MonkeyPatch, body: str = PROGRAM, report: Any = ...) -> None:
    """Replace the compiler with a script artifact and its report sidecar."""

    def compile_script(self: Any, prepared: Any) -> tuple[measure.Artifact, dict[str, Any]]:
        output = self.work / "variants" / self.variant.name / "app"
        output.parent.mkdir(parents=True)
        output.write_text(f"#!{sys.executable} -S\n{body}", encoding="utf-8")
        output.chmod(0o755)
        data = {"planeMap": PLANE_MAP, "requiresLibpython": True} if report is ... else report
        if data is not None:
            Path(f"{output}.report.json").write_text(json.dumps(data), encoding="utf-8")
        return measure.Artifact(output, output, output), measure.measured(durationMs=1.0)

    monkeypatch.setattr(harness._VariantRun, "compile", compile_script)
    # The unit tests use the test interpreter as the oracle.
    monkeypatch.setattr(harness, "ORACLE_PIN", sys.version_info[:2])


def run_tiny(tmp_path: Path, **options: Any) -> dict[str, Any]:
    manifest = options.pop("manifest", MANIFEST)
    scenario = load_scenario(make_scenario(tmp_path / "tiny", manifest))
    return measure_scenario(scenario, oracle=sys.executable, **options)


def only_variant(document: dict[str, Any]) -> dict[str, Any]:
    assert validate(document) == []
    (variant,) = document["variants"]
    return variant


def kinds(variant: dict[str, Any]) -> list[str]:
    return [failure["kind"] for failure in variant["failures"]]


# -- the manifest -------------------------------------------------------------


def test_the_committed_scenarios_load() -> None:
    directories = default_scenarios()
    names = [directory.name for directory in directories]
    assert "smoke" in names
    assert "hermes-typed-core" in names
    smoke = load_scenario(directories[names.index("smoke")])
    assert smoke.expected_exit_code == 3
    assert [variant.name for variant in smoke.variants] == ["native", "debug-info"]


@pytest.mark.parametrize(
    "old,new,problem",
    [
        ("schema = 1", "schema = 2", "schema must be 1"),
        ('name = "tiny"', 'name = "../tiny"', "must match"),
        ("iterations = 3", "iterations = 0", "at least 1"),
        ("iterations = 3", "iteratons = 3", "unknown key 'iteratons'"),
        ('entry = "main.py"', 'entry = "../name.txt"', "inside the source tree"),
        ('stdout = "stdout"', 'stdout = "../../etc/hosts"', "inside the scenario directory"),
        ('stdout = "stdout"', 'stdout = "absent"', "is not a file"),
        ('files = ["name.txt"]', 'env = { PYTHONPATH = "/x" }', "may not set PYTHONPATH"),
        ('name = "one"', 'name = "one"\ncompile = ["-o", "x"]', "the harness owns"),
        ('name = "one"', 'name = "one"\ncompile = ["--emit=ir"]', "the harness owns"),
        ('name = "one"', 'name = "one"\n[variants.planes]\nmax_iland = 0', "unknown key 'max_iland'"),
        ('name = "one"', 'name = "one"\n[[variants]]\nname = "one"', "appears twice"),
        ("[inputs]", '[dependencies]\nsite = "src"\n[inputs]', "needs a lock"),
        ("[inputs]", '[oracle]\ncommand = ["python3"]\n[inputs]', "must start with '{python}'"),
    ],
)
def test_the_manifest_fails_closed(tmp_path: Path, old: str, new: str, problem: str) -> None:
    assert old in MANIFEST
    root = make_scenario(tmp_path / "tiny", MANIFEST.replace(old, new))
    with pytest.raises(ManifestError, match="tiny") as error:
        load_scenario(root)
    assert any(problem in item for item in error.value.problems), error.value.problems


# -- the runner and the failure kinds -----------------------------------------


def test_a_matching_artifact_passes_and_is_measured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch)
    document = run_tiny(tmp_path)
    variant = only_variant(document)
    assert variant["status"] == "passed", variant["failures"]
    assert variant["parity"]["actualExitCode"] == 2
    metrics = variant["metrics"]
    assert len(metrics["coldStart"]["samples"]) == 3
    assert metrics["artifact"]["kind"] == "file"
    assert metrics["planes"]["native"] == 2
    assert metrics["planes"]["island"] == 1
    assert metrics["planes"]["demoted"] == 1
    assert metrics["requiresLibpython"]["value"] is True
    assert metrics["dependencyPayload"]["status"] == "unavailable"
    assert metrics["executedNativeShare"]["status"] == "unavailable"
    if sys.platform == "darwin" or shutil.which("clang"):
        assert metrics["memory"]["status"] == "measured", metrics["memory"]
        assert metrics["memory"]["median"] > 0
    assert document["summary"] == {"variants": 1, "passed": 1, "failed": 0, "unsupported": 0}

    receipt, summary = write_receipt(document, tmp_path / "out")
    assert receipt.name == f"tiny.{document['host']['population']}.json"
    assert validate(json.loads(receipt.read_text(encoding="utf-8"))) == []
    assert "| one | passed |" in summary.read_text(encoding="utf-8")
    assert str(tmp_path) not in receipt.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "body,kind",
    [
        (PROGRAM.replace("hello", "howdy"), "byte-mismatch"),
        (PROGRAM.replace('"done\\n"', '"done"'), "byte-mismatch"),
        (PROGRAM.replace("sys.exit(2)", "sys.exit(0)"), "byte-mismatch"),
        ("import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n", "run-failure"),
    ],
)
def test_a_wrong_run_is_classified_and_never_timed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, kind: str
) -> None:
    fake_compile(monkeypatch, body)
    variant = only_variant(run_tiny(tmp_path))
    assert variant["status"] == kind, variant["failures"]
    assert variant["metrics"]["coldStart"]["status"] == "unavailable"
    assert variant["metrics"]["memory"]["status"] == "unavailable"
    # The static measurements do not depend on the run.
    assert variant["metrics"]["artifact"]["status"] == "measured"


def test_a_hanging_artifact_is_a_run_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch, "import time\ntime.sleep(60)\n")
    # Long enough for the oracle, short enough for the sleeping artifact.
    variant = only_variant(run_tiny(tmp_path, manifest=MANIFEST.replace("timeout = 20", "timeout = 3")))
    assert variant["status"] == "run-failure"
    assert "timed out" in variant["failures"][0]["detail"]


def test_a_sample_that_changes_is_a_measurement_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "ran"
    flaky = (
        f"import pathlib\nmarker = pathlib.Path({str(marker)!r})\n"
        "again = marker.exists()\nmarker.touch()\n" + PROGRAM.replace('"hello"', '("later" if again else "hello")')
    )
    fake_compile(monkeypatch, flaky)
    variant = only_variant(run_tiny(tmp_path))
    assert variant["status"] == "measurement-failure"
    assert variant["metrics"]["coldStart"]["status"] == "failed"


@pytest.mark.parametrize(
    "report,expectation,kind",
    [
        (..., "max_island = 0", "plane-expectation"),
        (..., 'native = ["route"]', "plane-expectation"),
        (..., "requires_libpython = false", "plane-expectation"),
        (None, "max_island = 0", "measurement-failure"),
        ({"planeMap": {}, "requiresLibpython": False}, "max_island = 0", "measurement-failure"),
    ],
)
def test_plane_expectations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, report: Any, expectation: str, kind: str
) -> None:
    fake_compile(monkeypatch, report=report)
    manifest = MANIFEST + f"[variants.planes]\n{expectation}\n"
    variant = only_variant(run_tiny(tmp_path, manifest=manifest))
    assert variant["status"] == kind, variant["failures"]


def test_a_stale_expectation_is_an_oracle_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch)
    scenario = load_scenario(make_scenario(tmp_path / "tiny"))
    scenario.expected_stdout.write_bytes(b"hello moon\n")
    document = measure_scenario(scenario, oracle=sys.executable)
    variant = only_variant(document)
    assert document["oracle"]["matchesExpected"] is False
    assert variant["status"] == "oracle-mismatch"
    assert variant["parity"]["status"] == "unavailable"


def test_the_oracle_sees_no_site_packages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch)
    # pytest is installed for the test interpreter; the oracle must not find it.
    scenario = load_scenario(make_scenario(tmp_path / "tiny", program="import pytest\n"))
    document = measure_scenario(scenario, oracle=sys.executable)
    assert document["oracle"]["exitCode"] == 1
    assert only_variant(document)["status"] == "oracle-mismatch"


def test_a_missing_runner_is_its_own_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch)
    manifest = MANIFEST + 'target = "riscv64-linux-musl"\n'
    document = run_tiny(tmp_path, manifest=manifest)
    variant = only_variant(document)
    assert variant["status"] == "unsupported-runner"
    assert variant["metrics"]["artifact"]["status"] == "measured"
    assert variant["metrics"]["coldStart"]["status"] == "unavailable"
    assert document["summary"]["unsupported"] == 1


def test_an_unpinned_oracle_is_missing_runner_support(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch)
    monkeypatch.setattr(harness, "ORACLE_PIN", (2, 7))
    document = run_tiny(tmp_path)
    assert document["oracle"]["status"] == "unavailable"
    assert only_variant(document)["status"] == "unsupported-runner"


@pytest.mark.parametrize(
    "returncode,stderr,kind",
    [
        (3, b"main.py:1:1: PS2002: call to eval is not lowered\n", "compile-refusal"),
        (1, b"error: PS4302: the dependency cannot be bundled\n", "compile-refusal"),
        (1, b"Traceback (most recent call last):\nKeyError: 'x'\n", "compile-error"),
        (-11, b"", "compile-error"),
    ],
)
def test_compile_failures_split_refusals_from_errors(returncode: int, stderr: bytes, kind: str) -> None:
    done = Completed(b"", stderr, returncode, 1.0, None)
    assert harness.classify_compile_failure(done)[0] == kind


# -- extension points ---------------------------------------------------------


def test_extensions_add_payload_and_measurements(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_compile(monkeypatch)

    class Share:
        name = "executedNativeShare"

        def measure(self, context: Any) -> dict[str, Any]:
            assert context.check(context.run(())) == ""
            return measure.measured(value=0.5)

    class Broken:
        name = "broken"

        def measure(self, context: Any) -> dict[str, Any]:
            raise KeyError("boom")

    def payload(artifact: measure.Artifact) -> dict[str, Any]:
        return measure.measured(source="staged-manifest", bytes=7, files=1, distributions=[])

    extensions = Extensions(payload_readers=(payload,), measurers=(Share(), Broken()))
    variant = only_variant(run_tiny(tmp_path, extensions=extensions))
    assert variant["metrics"]["dependencyPayload"]["source"] == "staged-manifest"
    assert variant["metrics"]["executedNativeShare"] == {"status": "measured", "value": 0.5}
    assert variant["metrics"]["extensions"]["broken"]["status"] == "failed"
    assert variant["status"] == "measurement-failure"


def make_site(root: Path, lock_version: str = "1.0") -> tuple[Path, Path]:
    site = root / "site"
    (site / "tinydep").mkdir(parents=True)
    (site / "tinydep" / "__init__.py").write_text("VALUE = 'locked'\n", encoding="utf-8")
    info = site / "Tiny_Dep-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: Tiny_Dep\nVersion: 1.0\n", encoding="utf-8")
    (info / "RECORD").write_text("tinydep/__init__.py,,\n", encoding="utf-8")
    lock = root / "pylock.toml"
    lock.write_text(
        f'lock-version = "1.0"\n[[packages]]\nname = "tiny-dep"\nversion = "{lock_version}"\n', encoding="utf-8"
    )
    return site, lock


def test_the_oracle_imports_locked_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = "import tinydep\nprint(tinydep.VALUE)\n"
    fake_compile(monkeypatch, "print('locked')\n")
    manifest = MANIFEST.replace('stderr = "stderr"\nexit_code = 2\n', "").replace(
        "iterations = 3", 'iterations = 1\nlock = "pylock.toml"'
    )
    manifest = manifest.replace("[inputs]", '[dependencies]\nsite = "site"\n[inputs]')
    root = make_scenario(tmp_path / "tiny", manifest, program)
    make_site(root)
    (root / "stdout").write_bytes(b"locked\n")
    document = measure_scenario(load_scenario(root), oracle=sys.executable)
    assert only_variant(document)["status"] == "passed", document["variants"][0]["failures"]
    assert document["dependencies"]["distributions"] == [{"name": "tiny-dep", "version": "1.0"}]
    assert document["scenario"]["lock"]["file"] == "pylock.toml"


@pytest.mark.parametrize("problem", ["version", "stray"])
def test_an_unlocked_site_directory_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    fake_compile(monkeypatch)
    site, lock = make_site(tmp_path, "2.0" if problem == "version" else "1.0")
    if problem == "stray":
        (site / "extra.py").write_text("", encoding="utf-8")
    root = make_scenario(tmp_path / "tiny", MANIFEST.replace("iterations = 3", 'iterations = 1\nlock = "pylock.toml"'))
    shutil.copy(lock, root / "pylock.toml")
    scenario = load_scenario(root)
    with pytest.raises(DependencyError):
        LockedSiteDirectory(site).prepare(scenario, tmp_path)
    document = measure_scenario(
        scenario, oracle=sys.executable, extensions=Extensions(dependencies=LockedSiteDirectory(site))
    )
    assert only_variant(document)["status"] == "dependency-failure"
    assert document["oracle"]["status"] == "unavailable"


def test_the_dependency_payload_is_read_from_the_artifact_tree(tmp_path: Path) -> None:
    bundle = tmp_path / "app"
    site = bundle / "lib" / "python3.14" / "site-packages"
    info = site / "dep-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Name: dep\nVersion: 1.0\n", encoding="utf-8")
    (site / "dep.py").write_bytes(b"12345")
    (bundle / "bin").mkdir()
    executable = bundle / "bin" / "app"
    executable.write_bytes(b"x" * 10)
    payload = measure.dependency_payload(measure.Artifact(executable, bundle, bundle))
    assert payload["source"] == "artifact-site-packages"
    assert payload["files"] == 2
    assert payload["distributions"] == [{"name": "dep", "version": "1.0"}]
    size = measure.artifact_size(measure.Artifact(executable, bundle, bundle))
    assert size == {"status": "measured", "kind": "directory", "bytes": payload["bytes"] + 10, "files": 3}


def test_network_scenarios_are_opt_in_for_the_default_list(monkeypatch: pytest.MonkeyPatch) -> None:
    names = [path.name for path in default_scenarios()]
    assert "smoke" in names
    assert "deps-pure" not in names
    assert "backend-core" not in names
    assert "hermes-server-core" not in names
    monkeypatch.setenv("PYSC_NETWORK_TESTS", "1")
    names = [path.name for path in default_scenarios()]
    assert "deps-pure" in names
    assert "backend-core" in names
    assert "hermes-server-core" in names
    backend = load_scenario(next(path for path in default_scenarios() if path.name == "backend-core"))
    assert [variant.name for variant in backend.variants] == ["native-core", "mixed-bundle"]
    hermes = load_scenario(next(path for path in default_scenarios() if path.name == "hermes-server-core"))
    assert [variant.name for variant in hermes.variants] == ["native-core", "mixed-bundle"]


# -- processes ----------------------------------------------------------------


def test_every_run_starts_from_a_clean_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", "/host/packages")
    source = tmp_path / "input.txt"
    source.write_text("in", encoding="utf-8")
    sandbox = Sandbox(tmp_path / "work", [source], {"APP_MODE": "test"})
    sandbox.reset()
    (sandbox.run_dir / "left-over").touch()
    sandbox.reset()
    assert [path.name for path in sandbox.run_dir.iterdir()] == ["input.txt"]
    env = sandbox.env()
    assert env["APP_MODE"] == "test"
    assert "PYTHONPATH" not in env
    assert env["HOME"] == str(sandbox.home)


def test_a_process_that_cannot_start_is_an_execution_error(tmp_path: Path) -> None:
    with pytest.raises(ExecutionError, match="could not start"):
        run_process([str(tmp_path / "absent")], cwd=tmp_path, env={}, timeout=5)


# -- the schema ---------------------------------------------------------------


@pytest.fixture
def passing_document(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    fake_compile(monkeypatch)
    document = run_tiny(tmp_path)
    assert validate(document) == []
    return document


@pytest.mark.parametrize(
    "path,value,problem",
    [
        (("schemaVersion",), 2, "schemaVersion"),
        (("extra",), 1, "unknown key 'extra'"),
        (("host", "population"), "other-population", "population"),
        (("summary", "passed"), 0, "summary"),
        (("variants", 0, "status"), "byte-mismatch", "does not follow"),
        (("variants", 0, "parity", "stdout"), False, "did not match"),
        (("variants", 0, "metrics", "memory"), {"status": "unavailable"}, "missing 'reason'"),
        (("variants", 0, "metrics", "coldStart", "samples"), [1.0], "3 samples"),
        (("variants", 0, "metrics", "artifact", "bytes"), -1, "invalid value"),
        (("variants", 0, "metrics", "planes", "status"), "estimated", "known status"),
        (("oracle", "matchesExpected"), False, "verified oracle"),
    ],
)
def test_the_validator_refuses_a_broken_document(
    passing_document: dict[str, Any], path: tuple[Any, ...], value: Any, problem: str
) -> None:
    document = copy.deepcopy(passing_document)
    node: Any = document
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    problems = validate(document)
    assert any(problem in item for item in problems), problems


def test_an_invalid_document_is_never_written(passing_document: dict[str, Any], tmp_path: Path) -> None:
    passing_document["schema"] = "other"
    with pytest.raises(InvalidReceipt):
        write_receipt(passing_document, tmp_path / "refused")
    assert not (tmp_path / "refused").exists()


def test_the_command_line_validates_and_rejects(
    passing_document: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(passing_document), encoding="utf-8")
    assert main(["--validate", str(receipt)]) == 0
    receipt.write_text("{}", encoding="utf-8")
    assert main(["--validate", str(receipt)]) == 2
    assert main([str(tmp_path / "no-scenario")]) == 2
    assert "invalid scenario" in capsys.readouterr().err


# -- end to end ---------------------------------------------------------------


@pytest.mark.skipif(not (shutil.which("zig") or shutil.which("clang")), reason="needs a C toolchain driver")
def test_the_smoke_scenario_end_to_end(tmp_path: Path) -> None:
    if resolve_oracle() is None:
        pytest.skip("no pinned CPython 3.14 oracle on this host")
    smoke = next(path for path in default_scenarios() if path.name == "smoke")
    assert main([str(smoke), "--outdir", str(tmp_path), "--iterations", "2"]) == 0
    (receipt,) = tmp_path.glob("smoke.*.json")
    document = json.loads(receipt.read_text(encoding="utf-8"))
    assert validate(document) == []
    assert document["summary"] == {"variants": 2, "passed": 2, "failed": 0, "unsupported": 0}
    for variant in document["variants"]:
        assert variant["metrics"]["planes"]["native"] == 2
        assert variant["metrics"]["requiresLibpython"]["value"] is False
        assert variant["metrics"]["coldStart"]["status"] == "measured"


# -- locked artifact dependency receipts --------------------------------------


def test_locked_artifact_provider_refuses_a_native_wheel_the_target_cannot_load(tmp_path: Path) -> None:
    from benchmarks.app_receipts.artifact_dependencies import LockedArtifactProvider

    root = tmp_path / "scenario"
    (root / "src").mkdir(parents=True)
    (root / "expected").mkdir()
    (root / "src" / "main.py").write_text("print('x')\n", encoding="utf-8")
    (root / "expected" / "stdout").write_text("x\n", encoding="utf-8")
    lock = root / "src" / "pylock.toml"
    lock.write_text(
        'lock-version = "1.0"\ncreated-by = "test"\nrequires-python = ">=3.14"\n'
        '[[packages]]\nname = "native-dep"\nversion = "1.0"\n'
        'wheels = [{ url = "https://files.pythonhosted.org/packages/x/native_dep-1.0-cp314-cp314-win_amd64.whl", '
        'size = 1, hashes = { sha256 = "' + "0" * 64 + '" } }]\n',
        encoding="utf-8",
    )
    (root / "scenario.toml").write_text(
        'schema = 1\nname = "native-missing"\nsource = "src"\nentry = "main.py"\nlock = "src/pylock.toml"\n'
        'network = true\n[expected]\nstdout = "expected/stdout"\n[[variants]]\nname = "bundle"\n',
        encoding="utf-8",
    )
    scenario = load_scenario(root)
    with pytest.raises(DependencyError, match="cannot select|PS3106"):
        LockedArtifactProvider().prepare(scenario, tmp_path / "work")


def test_dependency_manifest_evidence_has_hashes_sizes_and_licenses(tmp_path: Path) -> None:
    from benchmarks.app_receipts.artifact_dependencies import DependencyArtifacts, dependency_manifest_payload

    root = tmp_path / "bundle"
    executable = root / "bin" / "app"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"x")
    site = root / "lib" / "python3.14.9" / "site-packages"
    info = site / "tinydep-1.0.dist-info"
    info.mkdir(parents=True)
    payload = site / "tinydep.py"
    license_file = info / "licenses" / "LICENSE"
    license_file.parent.mkdir()
    payload.write_bytes(b"print(1)\n")
    license_file.write_bytes(b"license text\n")
    (info / "RECORD").write_text("tinydep.py,,\ntinydep-1.0.dist-info/licenses/LICENSE,,\n", encoding="utf-8")
    document = {
        "schema": "pyscriptc.bundle-artifacts",
        "lockSha256": "1" * 64,
        "sizes": {"dependencyBytes": 23, "dependencyFiles": 2},
        "artifacts": [
            {
                "distribution": "tinydep",
                "version": "1.0",
                "filename": "tinydep-1.0-py3-none-any.whl",
                "sha256": "2" * 64,
                "tag": "py3-none-any",
                "size": 100,
                "uncompressedSize": 23,
                "importNames": ["tinydep"],
                "pure": True,
            }
        ],
    }
    (root / "dependency-manifest.json").write_text(json.dumps(document), encoding="utf-8")
    artifact = measure.Artifact(executable=executable, root=root, output=root)
    payload_metric = dependency_manifest_payload(artifact)
    assert payload_metric["bytes"] == 23
    evidence = DependencyArtifacts().measure(type("Context", (), {"artifact": artifact})())
    row = evidence["artifacts"][0]
    assert row["sha256"] == "2" * 64
    assert row["payloadBytes"] == len(b"print(1)\n") + len(b"license text\n")
    assert row["licenseTree"] is True
