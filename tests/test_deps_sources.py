# SPDX-License-Identifier: Apache-2.0
"""The dependency model (issue #1466): source discovery, precedence, conflicts,
freshness, provenance and compile activation.

uv and the wheel downloads are faked; one opt-in test runs the real uv over a
workspace and a requirements tree (PYSC_NETWORK_TESTS=1).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.test_deps import make_wheel, pylock, sha, wheel_entry

from pyscriptc import cli, deps, depsource, embed
from pyscriptc.bundleartifacts import select_wheels
from pyscriptc.bundletarget import target_from_lock
from pyscriptc.config import ConfigError, load_config
from pyscriptc.depsource import AmbiguousSourceError, DepsError, StaleLockError

TINY = make_wheel("tinydep", {"tinydep/__init__.py": b"def greet() -> str:\n    return 'hi'\n"})
TINY_FILE = "tinydep-1.0-py3-none-any.whl"
LOCK = pylock([wheel_entry("tinydep", "1.0", [(TINY_FILE, sha(TINY))])])
PROJECT = '[project]\nname = "demo"\nversion = "0"\ndependencies = ["tinydep"]\n'
PROGRAM = "from tinydep import greet\n\nprint(greet())\n"


@pytest.fixture
def uv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    state: dict[str, Any] = {"lock": LOCK, "calls": [], "cwds": [], "inputs": []}

    def run_uv(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        state["calls"].append(argv)
        state["cwds"].append(cwd)
        if argv[1:3] == ["pip", "compile"]:
            assert "--no-build" in argv
            state["inputs"].append(Path(argv[3]).read_text(encoding="utf-8"))
            Path(argv[argv.index("-o") + 1]).write_text(state["lock"], encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")
        assert argv[1] == "export" and "--frozen" in argv
        return subprocess.CompletedProcess(argv, 0, state["lock"], "")

    monkeypatch.setattr(deps, "_run_uv", run_uv)
    monkeypatch.setattr(deps, "_urlopen", lambda url: TINY)
    monkeypatch.setenv("PYSC_UV", "uv")
    monkeypatch.setenv("PYSC_NO_TELEMETRY", "1")
    monkeypatch.setenv("PYSC_CACHE_DIR", str(tmp_path / "cache"))
    return state


def tree(root: Path, files: dict[str, str]) -> Path:
    """Write a repository under `root`; the `.git` marker bounds discovery."""
    (root / ".git").mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return root


# ------------------------------------------------------------ every input form


def test_pyproject_dependencies_resolve_through_the_cache_lock(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT})
    report = deps.run_deps(root)
    assert report["provenance"]["kind"] == "pyproject"
    assert report["lockProvenance"] == "resolved"
    assert report["lock"] == str(root / "pylock.pyscriptc.toml")
    assert uv["inputs"] == ["tinydep\n"]


def test_a_script_without_a_block_belongs_to_its_project(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "src/app/main.py": PROGRAM})
    selection = depsource.discover(root / "src" / "app" / "main.py")
    assert selection.kind == "pyproject" and selection.project_dir == root


def test_a_pep723_script_ignores_the_project(uv: dict[str, Any], tmp_path: Path) -> None:
    block = '# /// script\n# dependencies = ["other"]\n# ///\n'
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "uv.lock": "version = 1\n", "tool.py": block})
    selection = depsource.discover(root / "tool.py")
    assert selection.kind == "pep723" and selection.requirements == ("other",)


def test_a_script_uv_lock_wins_over_its_block(uv: dict[str, Any], tmp_path: Path) -> None:
    block = '# /// script\n# dependencies = ["tinydep"]\n# ///\n'
    root = tree(tmp_path / "p", {"tool.py": block, "tool.py.lock": "version = 1\n"})
    report = deps.run_deps(root / "tool.py")
    assert report["lockProvenance"] == "uv.lock"
    assert "--script" in uv["calls"][0] and report["lock"].endswith("tool.py.lock")
    assert not (root / "pylock.tool.toml").exists()


def test_uv_lock_is_exported_frozen_and_never_rewritten(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "uv.lock": "version = 1\n"})
    report = deps.run_deps(root)
    assert (root / "uv.lock").read_text() == "version = 1\n"
    assert not (root / "pylock.pyscriptc.toml").exists()
    record = report["provenance"]
    assert record["kind"] == "uv.lock" and record["manifest"] == str(root / "pyproject.toml")
    assert record["lockDigest"] == deps.file_digest(b"version = 1\n")
    assert record["resolver"].startswith("uv export --format pylock.toml --frozen")
    assert "--no-default-groups" in record["resolver"]


def test_a_workspace_member_resolves_through_the_workspace_lock(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(
        tmp_path / "w",
        {
            "pyproject.toml": '[tool.uv.workspace]\nmembers = ["packages/*"]\nexclude = ["packages/out"]\n',
            "uv.lock": "version = 1\n",
            "packages/app/pyproject.toml": PROJECT,
            "packages/app/main.py": PROGRAM,
            "packages/out/pyproject.toml": PROJECT,
        },
    )
    member = root / "packages" / "app"
    report = deps.run_deps(member / "main.py")
    assert report["provenance"]["lock"] == str(root / "uv.lock")
    assert uv["cwds"] == [member]
    assert depsource.discover(root / "packages" / "out").kind == "pyproject"


def test_a_standard_pylock_is_consumed_directly(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pylock.toml": LOCK})
    report = deps.run_deps(root)
    assert report["lockProvenance"] == "pylock" and uv["calls"] == []
    assert report["provenance"]["resolver"] is None
    assert report["provenance"]["lockDigest"] == deps.file_digest((root / "pylock.toml").read_bytes())
    assert (root / "pylock.toml").read_text() == LOCK
    assert report["lanes"] == {"pure": 1}


def test_a_pylock_drops_the_project_entry_and_reads_archive_wheels(uv: dict[str, Any], tmp_path: Path) -> None:
    lock = pylock(
        [
            '[[packages]]\nname = "demo"\ndirectory = { path = "." }\n',
            '[[packages]]\nname = "sibling"\ndirectory = { path = "../sibling" }\n',
            f'[[packages]]\nname = "tinydep"\narchive = {{ url = "https://files.example/{TINY_FILE}", '
            f'hashes = {{ sha256 = "{sha(TINY)}" }} }}\n',
        ]
    )
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "pylock.toml": lock})
    report = deps.run_deps(root)
    rows = {p["name"]: p for p in report["packages"]}
    assert set(rows) == {"sibling", "tinydep"}
    assert rows["tinydep"]["lane"] == "pure"
    assert rows["sibling"]["lane"] == "sdist" and "build backend" in rows["sibling"]["reason"]


def test_requirements_files_follow_includes_and_constraints(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(
        tmp_path / "p",
        {
            "requirements.txt": "--index-url https://pypi.org/simple\n-r reqs/base.txt  # base\n-creqs/c.txt\n",
            "reqs/base.txt": "tinydep \\\n  --hash=sha256:00\n--requirement=more.txt\n",
            "reqs/more.txt": 'extra; python_version >= "3"\n',
            "reqs/c.txt": "tinydep==1.0\n",
        },
    )
    parsed = depsource.read_requirements(root / "requirements.txt")
    assert parsed.requirements == ("tinydep", 'extra; python_version >= "3"')
    assert parsed.constraints == ("tinydep==1.0",)
    assert parsed.options == ("--index-url https://pypi.org/simple",)
    assert [p.name for p in parsed.files] == ["requirements.txt", "base.txt", "more.txt", "c.txt"]
    report = deps.run_deps(root)
    # uv reads the user's own file, so its includes apply exactly as written
    assert uv["calls"][0][3] == str(root / "requirements.txt")
    assert report["provenance"]["kind"] == "requirements"
    assert report["provenance"]["resolver"].startswith("uv pip compile requirements.txt ")
    assert len(report["provenance"]["requirementFiles"]) == 4


def test_requirements_in_works_alone_and_as_an_explicit_argument(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"requirements.in": "tinydep\n", "requirements-dev.txt": "tinydep\n"})
    assert deps.run_deps(root)["provenance"]["manifest"].endswith("requirements.in")
    report = deps.run_deps(root / "requirements-dev.txt")
    # another file name caches beside, not over, the project's cache lock
    assert report["lock"].endswith("pylock.requirements-dev.toml")


@pytest.mark.parametrize(
    "line",
    [
        "-e .",
        "--editable=./pkg",
        "./vendor/pkg",
        "../pkg",
        "/abs/pkg",
        "pkg-1.0.tar.gz",
        "git+https://example.com/x.git",
        "pkg @ git+https://example.com/x.git",
        "pkg @ https://example.com/pkg-1.0.tar.gz",
        "pkg @ file:///tmp/pkg-1.0-py3-none-any.whl",
        "-r https://example.com/requirements.txt",
        "-r missing.txt",
    ],
)
def test_requirement_lines_that_would_build_or_fetch_blindly_are_refused(
    uv: dict[str, Any], tmp_path: Path, line: str
) -> None:
    root = tree(tmp_path / "p", {"requirements.txt": line + "\n"})
    with pytest.raises(DepsError):
        deps.run_deps(root)
    assert uv["calls"] == []


@pytest.mark.parametrize("requirement", ["pkg @ git+https://example.com/x.git", "./pkg"])
def test_manifest_requirements_are_refused_the_same_way(tmp_path: Path, requirement: str) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": f'[project]\ndependencies = ["{requirement}"]\n'})
    with pytest.raises(DepsError, match="never builds from source"):
        depsource.discover(root)


def test_a_lock_input_reports_source_tree_references_instead_of_refusing(uv: dict[str, Any], tmp_path: Path) -> None:
    manifest = '[project]\nname = "demo"\ndependencies = ["lib @ git+https://example.com/lib.git"]\n'
    lock = pylock(['[[packages]]\nname = "lib"\nvcs = { type = "git", url = "https://example.com/lib.git" }\n'])
    root = tree(tmp_path / "p", {"pyproject.toml": manifest, "pylock.toml": lock})
    (row,) = deps.run_deps(root)["packages"]
    assert row["lane"] == "sdist" and "build backend" in row["reason"]


def test_dependency_source_none_reports_no_lock(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT + '[tool.pyscriptc]\ndependency-source = "none"\n'})
    report = deps.run_deps(root)
    assert report["lock"] is None and report["packages"] == [] and uv["calls"] == []
    assert "lock none" in deps.render_text(report)


def test_an_https_wheel_reference_is_accepted() -> None:
    depsource.check_requirement("pkg @ https://example.com/pkg-1.0-py3-none-any.whl#sha256=00", "test")
    depsource.check_requirement('pkg[extra]>=1; platform_release >= "5/1"', "test")
    depsource.check_requirement("pkg @ https://user@example.com/pkg-1.0-py3-none-any.whl", "test")
    depsource.check_requirement("https://user@example.com/pkg-1.0-py3-none-any.whl", "test")


# ------------------------------------------------------------ precedence and conflicts


@pytest.mark.parametrize("lock", ["uv.lock", "pylock.toml"])
def test_a_lock_artifact_wins_over_every_loose_manifest(tmp_path: Path, lock: str) -> None:
    root = tree(
        tmp_path / "p",
        {"pyproject.toml": PROJECT, "requirements.txt": "other\n", "requirements.in": "third\n", lock: LOCK},
    )
    selection = depsource.discover(root)
    assert selection.lock == root / lock
    assert selection.shadowed == ("pyproject.toml", "requirements.in", "requirements.txt")


def test_two_lock_artifacts_are_ambiguous(tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "uv.lock": "version = 1\n", "pylock.toml": LOCK})
    with pytest.raises(AmbiguousSourceError, match="uv.lock, pylock.toml") as caught:
        depsource.discover(root)
    assert caught.value.code == "PS3103"


def test_differing_loose_manifests_are_ambiguous(tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "requirements.txt": "other\n"})
    with pytest.raises(AmbiguousSourceError, match="pyproject.toml, requirements.txt"):
        depsource.discover(root)


@pytest.mark.parametrize("extra", ["tinydep\n-c c.txt\n", "tinydep==1.0\n", "--pre\ntinydep\n"])
def test_a_constraint_pin_or_option_makes_manifests_differ(tmp_path: Path, extra: str) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "requirements.txt": extra, "c.txt": "tinydep<2\n"})
    with pytest.raises(AmbiguousSourceError):
        depsource.discover(root)


def test_agreeing_loose_manifests_follow_the_documented_order(tmp_path: Path) -> None:
    root = tree(
        tmp_path / "p",
        {"pyproject.toml": PROJECT, "requirements.in": "Tiny_Dep\n", "requirements.txt": "tiny-dep\n"},
    )
    (root / "pyproject.toml").write_text(PROJECT.replace('"tinydep"', '"tiny.dep"'), encoding="utf-8")
    selection = depsource.discover(root)
    assert selection.kind == "pyproject"
    assert selection.shadowed == ("requirements.in", "requirements.txt")


def test_a_pyproject_without_dependencies_does_not_compete(tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": "[tool.ruff]\n", "requirements.txt": "tinydep\n"})
    assert depsource.discover(root).kind == "requirements"


@pytest.mark.parametrize(
    ("chosen", "kind"),
    [
        ("pyproject.toml", "pyproject"),
        ("requirements.txt", "requirements"),
        ("uv.lock", "uv.lock"),
        ("pylock.toml", "pylock"),
        ("reqs/prod.txt", "requirements"),
        ("none", "none"),
    ],
)
def test_dependency_source_selects_the_input(tmp_path: Path, chosen: str, kind: str) -> None:
    root = tree(
        tmp_path / "p",
        {
            "pyproject.toml": PROJECT + f'[tool.pyscriptc]\ndependency-source = "{chosen}"\n',
            "requirements.txt": "other\n",
            "reqs/prod.txt": "third\n",
            "uv.lock": "version = 1\n",
            "pylock.toml": LOCK,
        },
    )
    selection = depsource.discover(root)
    assert selection.kind == kind and selection.explicit


def test_dependency_source_naming_an_absent_source_is_an_error(tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyscriptc.toml": 'dependency-source = "uv.lock"\n', "requirements.txt": "x\n"})
    with pytest.raises(DepsError, match="has no uv.lock"):
        depsource.discover(root)


def test_an_unknown_dependency_source_is_a_config_error(tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyscriptc.toml": 'dependency-source = "poetry"\n'})
    with pytest.raises(ConfigError, match="dependency-source"):
        load_config(root)


def test_a_script_block_can_name_a_project_source(tmp_path: Path) -> None:
    block = '# /// script\n# [tool.pyscriptc]\n# dependency-source = "requirements.txt"\n# ///\n'
    root = tree(tmp_path / "p", {"tool.py": block, "requirements.txt": "tinydep\n"})
    assert depsource.discover(root / "tool.py").kind == "requirements"


@pytest.mark.parametrize("lock", ["uv.lock", "pylock.toml"])
def test_a_lock_missing_a_declared_dependency_is_stale(uv: dict[str, Any], tmp_path: Path, lock: str) -> None:
    manifest = PROJECT.replace('"tinydep"', '"tinydep", "absent", "winonly; os_name == \'nt\'", "demo[x]"')
    root = tree(tmp_path / "p", {"pyproject.toml": manifest, lock: LOCK})
    with pytest.raises(StaleLockError, match="absent declared but not locked") as caught:
        deps.run_deps(root)
    assert caught.value.code == "PS3104"
    assert "winonly" not in str(caught.value)


@pytest.mark.parametrize("lock", ["uv.lock", "pylock.toml"])
def test_upgrade_never_rewrites_a_lock_artifact(uv: dict[str, Any], tmp_path: Path, lock: str) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, lock: LOCK})
    with pytest.raises(DepsError, match="never rewrites"):
        deps.run_deps(root, upgrade=True)
    assert uv["calls"] == []


# ------------------------------------------------------------ discovery bounds


def test_discovery_stops_at_the_repository_root(tmp_path: Path) -> None:
    tree(tmp_path, {"pyproject.toml": PROJECT})
    inner = tree(tmp_path / "inner", {"tool.py": "print(1)\n"})
    assert depsource.discover(inner / "tool.py").kind == "none"


def test_a_stray_requirements_file_above_a_plain_directory_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("tinydep\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "tool.py").write_text("print(1)\n", encoding="utf-8")
    assert depsource.discover(tmp_path / "sub" / "tool.py").kind == "none"


def test_discovery_never_reads_the_home_directory_from_below(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tree(tmp_path / "home", {"pyproject.toml": PROJECT})
    (home / "sub").mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert depsource.find_project_dir(home / "sub") is None


def test_a_directory_without_any_source_is_an_error_for_deps(tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {})
    with pytest.raises(DepsError, match="no dependency source"):
        deps.load_spec(root)


# ------------------------------------------------------------ freshness and reuse


def test_the_cache_lock_is_reused_until_an_included_file_changes(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"requirements.txt": "-r base.txt\n", "base.txt": "tinydep\n"})
    first = deps.run_deps(root)
    again = deps.run_deps(root)
    assert (first["lockProvenance"], again["lockProvenance"]) == ("resolved", "lock")
    assert len(uv["calls"]) == 1
    assert again["provenance"]["resolver"] == first["provenance"]["resolver"]
    assert again["artifactManifest"] == first["artifactManifest"]
    (root / "base.txt").write_text("tinydep>=1\n", encoding="utf-8")
    with pytest.raises(DepsError, match="stale"):
        deps.run_deps(root, frozen=True)
    changed = deps.run_deps(root)
    assert changed["lockProvenance"] == "resolved"
    assert changed["provenance"]["inputDigest"] != first["provenance"]["inputDigest"]


def test_the_manifest_dependencies_key_the_cache_lock(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT})
    deps.run_deps(root)
    (root / "pyproject.toml").write_text(PROJECT.replace('"tinydep"', '"tinydep>=1"'), encoding="utf-8")
    assert deps.run_deps(root)["lockProvenance"] == "resolved"


def test_the_resolved_lock_text_feeds_bundle_wheel_selection(uv: dict[str, Any], tmp_path: Path) -> None:
    """The normalized result is the input of the target artifact selection (#1461)."""
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT})
    resolution = deps.resolve(deps.load_spec(root))
    target = target_from_lock(embed.read_lock(), "linux-x86_64")
    (chosen,) = select_wheels(resolution.lock_text, target)
    assert (chosen.distribution, chosen.sha256) == ("tinydep", sha(TINY))


def test_the_artifact_manifest_carries_provenance_and_every_wheel(uv: dict[str, Any], tmp_path: Path) -> None:
    uv["lock"] = pylock(
        [
            wheel_entry("tinydep", "1.0", [(TINY_FILE, sha(TINY))]),
            wheel_entry(
                "fast",
                "2.0",
                [("fast-2.0-cp314-cp314-win_amd64.whl", "a" * 64), ("fast-2.0-cp314-cp314-linux_x86_64.whl", "b" * 64)],
            ),
        ]
    )
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT})
    report = deps.run_deps(root)
    path = Path(report["artifactManifest"])
    assert path.stem == deps.file_digest(path.read_bytes())
    document = json.loads(path.read_text(encoding="utf-8"))
    record = dict(report["provenance"])
    del record["status"]
    assert document["provenance"] == record and document["schema"] == 1
    rows = {p["name"]: p for p in document["packages"]}
    assert [w["sha256"] for w in rows["fast"]["wheels"]] == ["a" * 64, "b" * 64]
    assert "https://" not in path.read_text(encoding="utf-8")
    assert rows["tinydep"]["source_root"]
    text = deps.render_text(report)
    assert "input: pyproject" in text


# ------------------------------------------------------------ compile activation


def _compile(source: Path, tmp_path: Path) -> int:
    return cli.main(["compile", str(source), "--skip-check", "--emit", "ir", "-o", str(tmp_path / "out.ir.json")])


@pytest.mark.parametrize(
    "files",
    [
        {"pyproject.toml": PROJECT},
        {"pyproject.toml": PROJECT, "uv.lock": "version = 1\n"},
        {"pylock.toml": LOCK},
        {"requirements.txt": "tinydep\n"},
        {"requirements.in": "tinydep\n"},
    ],
    ids=["pyproject", "uv.lock", "pylock", "requirements.txt", "requirements.in"],
)
def test_compile_lowers_the_dependency_of_every_input_form(
    uv: dict[str, Any], tmp_path: Path, files: dict[str, str]
) -> None:
    root = tree(tmp_path / "p", {**files, "main.py": PROGRAM})
    assert _compile(root / "main.py", tmp_path) == 0
    module = json.loads((tmp_path / "out.ir.json").read_text(encoding="utf-8"))
    assert module["fences"] == []
    assert "tinydep.greet" in {fn["name"] for fn in module["functions"]}


def test_compile_follows_local_modules_to_find_the_external_import(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(
        tmp_path / "p",
        {
            "pyproject.toml": PROJECT,
            "main.py": "from helper import run\n\nrun()\n",
            "helper.py": "def run() -> None:\n    import tinydep\n",
        },
    )
    selection = depsource.activation(root / "main.py")
    assert selection is not None and selection.kind == "pyproject"


def test_a_compile_without_external_imports_touches_no_source(uv: dict[str, Any], tmp_path: Path) -> None:
    """Even an ambiguous project compiles when the program needs no dependency."""
    root = tree(
        tmp_path / "p",
        {"pyproject.toml": PROJECT, "requirements.txt": "other\n", "main.py": "import sys\n\nprint(1)\n"},
    )
    assert _compile(root / "main.py", tmp_path) == 0
    assert uv["calls"] == []
    assert not (root / "pylock.pyscriptc.toml").exists()


def test_local_modules_are_not_external(tmp_path: Path) -> None:
    root = tree(
        tmp_path / "p",
        {
            "pyproject.toml": PROJECT,
            "main.py": "import sys\nimport helper\nfrom pkg import f\nfrom lib import g\n",
            "helper.py": "from pkg.sub import f\n",
            "pkg/__init__.py": "from .sub import f\n",
            "pkg/sub.py": "import os\n",
            "src/lib/__init__.py": "def g() -> None:\n    pass\n",
        },
    )
    assert not depsource.imports_external_modules(root / "main.py")
    assert depsource.activation(root / "main.py") is None
    assert depsource.activation(root) is None


def test_compile_reports_an_ambiguity_by_code(
    uv: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "requirements.txt": "other\n", "main.py": PROGRAM})
    assert _compile(root / "main.py", tmp_path) != 0
    assert "PS3103" in capsys.readouterr().err


def test_dependency_source_none_turns_activation_off(uv: dict[str, Any], tmp_path: Path) -> None:
    root = tree(
        tmp_path / "p",
        {"pyproject.toml": PROJECT + '[tool.pyscriptc]\ndependency-source = "none"\n', "main.py": PROGRAM},
    )
    assert depsource.activation(root / "main.py") is None


def test_the_run_cache_key_follows_the_dependency_inputs(uv: dict[str, Any], tmp_path: Path) -> None:
    from pyscriptc.cli._main import _dependency_fingerprint

    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "uv.lock": "version = 1\n", "main.py": PROGRAM})
    before = _dependency_fingerprint(root / "main.py")
    assert _dependency_fingerprint(root / "main.py") == before
    (root / "uv.lock").write_text("version = 2\n", encoding="utf-8")
    assert _dependency_fingerprint(root / "main.py") != before


def test_the_run_cache_key_follows_the_cache_lock(uv: dict[str, Any], tmp_path: Path) -> None:
    from pyscriptc.cli._main import _dependency_fingerprint

    root = tree(tmp_path / "p", {"pyproject.toml": PROJECT, "main.py": PROGRAM})
    unresolved = _dependency_fingerprint(root / "main.py")
    deps.run_deps(root)
    resolved = _dependency_fingerprint(root / "main.py")
    assert resolved != unresolved
    deps.run_deps(root)
    assert _dependency_fingerprint(root / "main.py") == resolved


# ------------------------------------------------------------ network (opt-in)


@pytest.mark.skipif(
    os.environ.get("PYSC_NETWORK_TESTS") != "1" or shutil.which("uv") is None,
    reason="network test: set PYSC_NETWORK_TESTS=1 and install uv",
)
def test_network_real_uv_over_a_workspace_and_a_requirements_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYSC_UV", raising=False)
    monkeypatch.setenv("PYSC_CACHE_DIR", str(tmp_path / "cache"))
    member = '[project]\nname = "app"\nversion = "0"\nrequires-python = ">=3.12"\ndependencies = ["colorama==0.4.6"]\n'
    ws = tree(
        tmp_path / "ws",
        {"pyproject.toml": '[tool.uv.workspace]\nmembers = ["app"]\n', "app/pyproject.toml": member},
    )
    subprocess.run(["uv", "lock", "-q"], cwd=ws, check=True)
    locked = (ws / "uv.lock").read_bytes()
    report = deps.run_deps(ws / "app")
    assert [p["name"] for p in report["packages"]] == ["colorama"]
    assert (ws / "uv.lock").read_bytes() == locked
    reqs = tree(
        tmp_path / "rq",
        {"requirements.txt": "-r sub/base.txt\n-c sub/c.txt\n", "sub/base.txt": "colorama\n", "sub/c.txt": ""},
    )
    (reqs / "sub" / "c.txt").write_text("colorama==0.4.5\n", encoding="utf-8")
    report = deps.run_deps(reqs)
    assert [(p["name"], p["version"]) for p in report["packages"]] == [("colorama", "0.4.5")]
