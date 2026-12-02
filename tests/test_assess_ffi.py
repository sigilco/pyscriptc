# SPDX-License-Identifier: Apache-2.0
"""`pyscriptc assess` honors extern manifests (issue #1456).

An import a `--ffi` manifest binds compiles natively, so the assessment's
plane map, import ladder and libpython answer have to say so. The synthetic
manifest tests only analyse: nothing is compiled, so they need no toolchain.
The sqlite receipt compares `assess` against `run --report` on the committed
differential probe.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pyscriptc import assess, cli, imports

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "packaging" / "adapters" / "pyscriptc-sqlite"
PROBE = ROOT / "probes" / "differential" / "sqlite3_params.py"

MANIFEST = """[manifest]
module = "demo_kv"
ps_abi = 1
format = 1

[[source]]
path = "kv.c"

[[fn]]
name = "size"
py = "(path: str) -> int"
c_symbol = "kv_size"
abi = "ps_ffi_kv_size"
"""

SCRIPT = """import demo_kv


def stored(path: str) -> int:
    return demo_kv.size(path)


def main() -> None:
    print(stored("a.db"))


main()
"""

FROM_SCRIPT = """from demo_kv import size


def main() -> None:
    print(size("a.db"))


main()
"""


def _manifest(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "kv.c").write_text("long kv_size(const char *path) { return 0; }\n", encoding="utf-8")
    path = directory / "ffi.toml"
    path.write_text(MANIFEST, encoding="utf-8")
    return path


def _script(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "app.py"
    path.write_text(source, encoding="utf-8")
    return path


def _assess_json(capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    code = cli.main(["assess", *args, "--json"])
    assert code == 0
    return json.loads(capsys.readouterr().out)


def _assert_native(report: dict) -> None:
    assert report["summary"]["requiresLibpython"] is False
    assert report["summary"]["definitions"]["island"] == 0
    assert report["summary"]["imports"]["island"] == 0
    assert report["islandImports"] == []
    assert report["planeMap"]["moduleTopLevel"] == "native"
    assert set(report["planeMap"]["functions"].values()) == {"native"}
    assert report["islandRouting"]["policyLines"] == []
    assert report["notes"] == []


@pytest.mark.parametrize("source", [SCRIPT, FROM_SCRIPT], ids=["import", "from-import"])
def test_assess_applies_the_ffi_flag(source: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script(tmp_path, source)
    manifest = _manifest(tmp_path / "adapter")

    report = _assess_json(capsys, str(script), "--ffi", str(manifest))

    _assert_native(report)
    assert [(row["name"], row["ladder"], row["requiresLibpython"]) for row in report["imports"]] == [
        ("demo_kv", "native", False)
    ]

    assert cli.main(["assess", str(script), "--ffi", str(manifest)]) == 0
    text = capsys.readouterr().out
    assert "demo_kv: native" in text
    assert "(no island routes needed)" in text
    assert "requires libpython" not in text


def test_assess_without_the_manifest_reports_the_island(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script(tmp_path, SCRIPT)

    report = _assess_json(capsys, str(script))

    assert report["summary"]["requiresLibpython"] is True
    assert report["islandImports"] == ["demo_kv"]


def test_assess_applies_the_config_manifests_to_a_directory(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    app = tmp_path / "kvapp"
    app.mkdir()
    _manifest(app / "adapter")
    (app / "pyproject.toml").write_text(
        '[project]\nname = "kvapp"\nversion = "0.1.0"\n\n[tool.pyscriptc]\nffi = ["adapter/ffi.toml"]\n',
        encoding="utf-8",
    )
    (app / "__init__.py").write_text("", encoding="utf-8")
    (app / "main.py").write_text(SCRIPT, encoding="utf-8")

    report = _assess_json(capsys, str(app))

    _assert_native(report)


def test_assess_library_call_applies_the_config_manifests(tmp_path: Path) -> None:
    _manifest(tmp_path / "adapter")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "kvapp"\nversion = "0.1.0"\n\n[tool.pyscriptc]\nffi = ["adapter/ffi.toml"]\n',
        encoding="utf-8",
    )
    script = _script(tmp_path, SCRIPT)

    _assert_native(assess.assess(script))


def test_assess_keeps_other_island_imports_beside_a_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _script(tmp_path, "import demo_kv\nimport somepkg\n\n\ndef main() -> None:\n    pass\n\n\nmain()\n")
    manifest = _manifest(tmp_path / "adapter")

    report = _assess_json(capsys, str(script), "--ffi", str(manifest))

    assert report["summary"]["requiresLibpython"] is True
    assert report["islandImports"] == ["somepkg"]


def test_assess_never_routes_a_manifest_module_to_the_island(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A member outside the manifest is a fence, not an island route."""

    script = _script(tmp_path, 'import demo_kv\n\n\ndef main() -> None:\n    demo_kv.drop("a.db")\n\n\nmain()\n')
    manifest = _manifest(tmp_path / "adapter")

    report = _assess_json(capsys, str(script), "--ffi", str(manifest))

    assert report["islandImports"] == []
    assert report["imports"][0]["routing"] == "fenced"
    assert report["imports"][0]["requiresLibpython"] is False
    assert 'demo_kv = "island"' not in report["islandRouting"]["policyLines"]


def test_imports_sibling_outside_the_manifest_wins_its_root(tmp_path: Path) -> None:
    """A manifest binds exact names: an unclaimed submodule keeps its island lane."""

    from pyscriptc.ffi_manifest import load_manifest

    script = _script(tmp_path, "import demo_kv\nimport demo_kv.extra\n")
    manifest = load_manifest(_manifest(tmp_path / "adapter"))

    report = imports.build_report(script, ffi=[manifest])

    assert report["summary"]["islandImports"] == ["demo_kv.extra"]
    assert report["summary"]["requiresLibpython"] is True


def test_assess_refuses_a_bad_manifest_like_compile(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    script = _script(tmp_path, SCRIPT)

    code = cli.main(["assess", str(script), "--ffi", str(tmp_path / "missing.toml")])

    assert code == 1
    assert "PS4001" in capsys.readouterr().err


def _sqlite_manifest() -> Path:
    """The adapter manifest with its vendored amalgamation, or a skip offline."""

    spec = importlib.util.spec_from_file_location("sqlite_fetch_vendor", ADAPTER / "fetch_vendor.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        module.fetch()
    except OSError as exc:  # offline: the pin can not be fetched
        pytest.skip(f"cannot fetch the pinned sqlite amalgamation: {exc}")
    return ADAPTER / "ffi.toml"


def test_config_declared_manifest_is_loaded_once_for_run(tmp_path: Path) -> None:
    manifest_dir = tmp_path / "adapter"
    manifest_dir.mkdir()
    (manifest_dir / "ffi.toml").write_text(
        '[manifest]\nmodule = "demo_kv"\nps_abi = 1\nformat = 1\n\n'
        '[[fn]]\nname = "size"\npy = "(path: str) -> int"\nc_symbol = "kv_size"\nabi = "ps_ffi_kv_size"\n',
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "kvapp"\nversion = "0.1.0"\n\n[tool.pyscriptc]\nffi = ["adapter/ffi.toml"]\n',
        encoding="utf-8",
    )
    script = tmp_path / "app.py"
    script.write_text('print("ok")\n', encoding="utf-8")

    got = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "run", str(script), "--skip-check"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert got.returncode == 0, got.stderr
    assert got.stdout == "ok\n"


@pytest.mark.skipif(shutil.which("clang") is None and shutil.which("zig") is None, reason="clang or zig required")
def test_receipt_assess_and_run_report_agree_on_the_sqlite_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = _sqlite_manifest()
    report_file = tmp_path / "run_report.json"
    proc = subprocess.run(
        [sys.executable, "-m", "pyscriptc", "run", str(PROBE), "--ffi", str(manifest), f"--report={report_file}"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr
    run_report = json.loads(report_file.read_text(encoding="utf-8"))

    report = _assess_json(capsys, str(PROBE), "--ffi", str(manifest))

    assert run_report["requiresLibpython"] is False
    assert report["planeMap"] == run_report["planeMap"]
    assert report["summary"]["requiresLibpython"] == run_report["requiresLibpython"]
    assert report["islandImports"] == run_report["islandImports"]
    _assert_native(report)
