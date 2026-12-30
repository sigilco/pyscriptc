"""Cheap PR-time checks for the release-only steps.

The release matrix takes about 20 minutes and its auxiliary steps (the version
stamp, the runtime pack builder) only run there. Three rehearsal failures for
v0.8.0 came from these steps (a SHA read as a version, a pwsh-only default
shell, a keyword argument the typed embed module no longer takes), none of
them from the compiler. These tests run the same steps in seconds.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tarfile
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASE_YML = ROOT / ".github" / "workflows" / "release.yml"
PACK_SCRIPT = ROOT / "scripts" / "build_runtime_pack.py"


def _stamp_steps() -> list[tuple[str, str]]:
    """(shell, run script) of every `Stamp release version` step in release.yml."""
    lines = RELEASE_YML.read_text(encoding="utf-8").splitlines()
    found: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        if line.strip() != "- name: Stamp release version":
            continue
        indent = len(line) - len(line.lstrip()) + 2
        shell = ""
        script: list[str] = []
        cursor = index + 1
        while cursor < len(lines):
            current = lines[cursor]
            if current.strip() and len(current) - len(current.lstrip()) < indent:
                break
            stripped = current.strip()
            if stripped.startswith("shell:"):
                shell = stripped.split(":", 1)[1].strip()
            if stripped == "run: |":
                cursor += 1
                while cursor < len(lines) and (
                    not lines[cursor].strip() or len(lines[cursor]) - len(lines[cursor].lstrip()) > indent
                ):
                    script.append(lines[cursor])
                    cursor += 1
                continue
            cursor += 1
        found.append((shell, textwrap.dedent("\n".join(script))))
    return found


def _named_run_script(workflow: Path, step_name: str) -> str:
    """The `run: |` body of one named workflow step, dedented."""
    lines = workflow.read_text(encoding="utf-8").splitlines()
    start = next(index for index, line in enumerate(lines) if line.strip() == f"- name: {step_name}")
    indent = len(lines[start]) - len(lines[start].lstrip())
    cursor = start + 1
    while cursor < len(lines):
        line = lines[cursor]
        if line.strip() == "run: |":
            break
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            raise AssertionError(f"{step_name}: no run block")
        cursor += 1
    else:
        raise AssertionError(f"{step_name}: no run block")
    run_indent = len(lines[cursor]) - len(lines[cursor].lstrip())
    cursor += 1
    script: list[str] = []
    while cursor < len(lines):
        line = lines[cursor]
        if line.strip() and len(line) - len(line.lstrip()) <= run_indent:
            break
        script.append(line)
        cursor += 1
    return textwrap.dedent("\n".join(script))


def test_release_workflow_has_stamp_steps() -> None:
    assert len(_stamp_steps()) == 2


def test_windows_release_rows_encode_the_graduation_decision() -> None:
    """windows-x86_64 runs the same strict smoke as every release row.

    windows-arm64 remains the explicitly experimental probe row until its host
    binary graduates as a separate support decision.
    """
    lines = RELEASE_YML.read_text(encoding="utf-8").splitlines()
    rows = {
        line.strip().split(": ", 1)[1]: index for index, line in enumerate(lines) if line.strip().startswith("target: ")
    }
    x64 = lines[rows["windows-x86_64"] : rows["windows-x86_64"] + 4]
    arm64 = lines[rows["windows-arm64"] : rows["windows-arm64"] + 4]
    assert not any("experimental: true" in line for line in x64)
    assert any("experimental: true" in line for line in arm64)


def test_macos_runtime_pack_stays_off_the_apple_runner_pool() -> None:
    """Issue #2777: reshaping the pinned macOS asset does not need a macOS host."""
    text = RELEASE_YML.read_text(encoding="utf-8")
    block = text.split("  runtime-pack:", 1)[1].split("\n  browser-bundle:", 1)[0]
    row = block.split("- platform: macos-arm64", 1)[1].split("- platform:", 1)[0]
    assert "runner: ubuntu-24.04" in row
    assert "runner: macos-" not in row


@pytest.mark.parametrize(
    ("ref", "expected"),
    [("v0.8.0", "0.8.0"), ("v0.9.0-beta.1", "0.9.0-beta.1"), ("", "9.9.9")],
)
def test_stamp_step_names_the_version_for_a_tag_or_a_dispatch(tmp_path: Path, ref: str, expected: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "9.9.9"\n', encoding="utf-8")
    (tmp_path / "src" / "pyscriptc").mkdir(parents=True)
    for shell, script in _stamp_steps():
        # The matrix includes Windows, whose default shell is pwsh: the step must pick bash.
        assert shell == "bash"
        done = subprocess.run(
            ["bash", "-c", script],
            cwd=tmp_path,
            env={"PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin", "PYSC_RELEASE_VERSION": ref},
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr
        stamped = (tmp_path / "src" / "pyscriptc" / "_release.py").read_text(encoding="utf-8")
        assert stamped == f'VERSION = "{expected}"\n'


def test_release_workflow_pins_and_verifies_the_draft_release_tag() -> None:
    """A tag run must not depend on action-gh-release's ref inference (issue #2273)."""
    text = RELEASE_YML.read_text(encoding="utf-8")
    assert "id: draft-release" in text
    assert "tag_name: ${{ github.ref_name }}" in text
    assert "target_commitish: ${{ github.sha }}" in text
    assert "- name: Verify the draft release tag" in text
    assert "steps.draft-release.outputs.id" in text
    assert 'tag="$(gh api "repos/$GITHUB_REPOSITORY/releases/$RELEASE_ID" --jq .tag_name)"' in text
    assert 'gh api -X PATCH "repos/$GITHUB_REPOSITORY/releases/$RELEASE_ID"' in text
    assert '-f "tag_name=$TAG" -f "target_commitish=$GITHUB_SHA"' in text


def test_draft_release_verification_repairs_an_untagged_draft(tmp_path: Path) -> None:
    """The v0.12.0 failure was repairable by PATCH; the workflow now does that itself."""
    script = _named_run_script(RELEASE_YML, "Verify the draft release tag")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{tmp_path}/gh.log"\n'
        'if [ "$2" = "-X" ]; then\n'
        f'  touch "{tmp_path}/patched"\n'
        "  exit 0\n"
        "fi\n"
        f'if [ -f "{tmp_path}/patched" ]; then echo v9.9.9; else echo untagged; fi\n',
        encoding="utf-8",
    )
    gh.chmod(0o755)
    done = subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        env={
            "PATH": str(bin_dir) + ":/usr/bin:/bin",
            "GITHUB_REPOSITORY": "sigilco/pyscriptc",
            "GITHUB_SHA": "abc123",
            "RELEASE_ID": "123",
            "TAG": "v9.9.9",
        },
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    calls = (tmp_path / "gh.log").read_text(encoding="utf-8").splitlines()
    assert calls == [
        "api repos/sigilco/pyscriptc/releases/123 --jq .tag_name",
        "api -X PATCH repos/sigilco/pyscriptc/releases/123 -f tag_name=v9.9.9 -f target_commitish=abc123",
        "api repos/sigilco/pyscriptc/releases/123 --jq .tag_name",
    ]


def test_bench_release_upload_waits_for_the_tagged_draft(tmp_path: Path) -> None:
    """The short bench workflow used to finish before release.yml drafted the release."""
    script = _named_run_script(ROOT / ".github" / "workflows" / "bench.yml", "Attach the bench JSON to the release")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state = tmp_path / "api-count"
    uploads = tmp_path / "uploads"
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'if [ "$1" = api ]; then\n'
        '  count="$(cat "$GH_MOCK_STATE" 2>/dev/null || echo 0)"\n'
        "  count=$((count + 1))\n"
        '  echo "$count" > "$GH_MOCK_STATE"\n'
        '  [ "$count" -ge 3 ]\n'
        'elif [ "$1" = release ]; then\n'
        '  echo "$*" >> "$GH_MOCK_UPLOADS"\n'
        "else\n"
        "  exit 2\n"
        "fi\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    sleep = bin_dir / "sleep"
    sleep.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    sleep.chmod(0o755)
    done = subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "BENCH_ID": "v0.0.0",
            "GITHUB_REPOSITORY": "sigilco/pyscriptc",
            "GH_MOCK_STATE": str(state),
            "GH_MOCK_UPLOADS": str(uploads),
        },
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert state.read_text(encoding="utf-8").strip() == "3"
    lines = uploads.read_text(encoding="utf-8").splitlines()
    assert "release upload v0.0.0 bench-v0.0.0.json --clobber" in lines
    assert not [line for line in lines if "infer-v0.0.0.json" in line]


def test_runtime_pack_script_builds_from_a_synthetic_asset(tmp_path: Path) -> None:
    """The pack builder runs end to end on a tiny fake PBS asset, with the share/ trim."""
    version = ".".join(map(str, sys.version_info[:2]))
    payload = tmp_path / "payload" / "python"
    (payload / "include").mkdir(parents=True)
    (payload / "include" / "Python.h").write_text("", encoding="utf-8")
    (payload / "lib" / f"python{version}").mkdir(parents=True)
    (payload / "lib" / f"python{version}" / "os.py").write_text("", encoding="utf-8")
    (payload / "lib" / f"python{version}" / "LICENSE.txt").write_text("license", encoding="utf-8")
    (payload / "lib" / "libpython3.so").write_text("", encoding="utf-8")
    (payload / "bin").mkdir()
    (payload / "bin" / f"python{version}").write_text("", encoding="utf-8")
    (payload / "share" / "terminfo").mkdir(parents=True)
    (payload / "share" / "terminfo" / "x").write_text("", encoding="utf-8")

    asset = tmp_path / "cpython-fake.tar.gz"
    with tarfile.open(asset, "w:gz") as tar:
        tar.add(payload, arcname="python")
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    lock = tmp_path / "runtime.lock.toml"
    lock.write_text(
        f'schema = 1\nrelease = "1"\ncpython = "{version}.0"\n\n[runtime."{version}.0".linux-x86_64]\n'
        f'pbs_asset = "{asset.name}"\nsha256 = "{digest}"\n',
        encoding="utf-8",
    )
    out = tmp_path / "out"
    done = subprocess.run(
        [
            sys.executable,
            str(PACK_SCRIPT),
            "--platform",
            "linux-x86_64",
            "--lock",
            str(lock),
            "--asset",
            str(asset),
            "-o",
            str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    packs = list(out.glob("pyscriptc-runtime-*-linux-x86_64.tar.zst"))
    assert len(packs) == 1
    with tarfile.open(packs[0], "r:zst") as tar:
        names = tar.getnames()
    assert "include/Python.h" in names
    assert "lib/libpython3.so" in names
    assert "LICENSE.txt" in names
    assert not [name for name in names if "share" in name]


def test_prebuilt_builder_installs_the_zig_shim_before_harvesting() -> None:
    """The compiler subprocess installs its own zig shim; that PATH edit does
    not propagate back to the builder parent (issue #2562)."""
    script = (ROOT / "packaging" / "build_prebuilts.py").read_text(encoding="utf-8")
    assert "from pyscriptc.zigshim import ensure_on_path" in script
    shim = script.index("if not ensure_on_path():")
    harvest = script.index("for target in TARGETS:")
    assert shim < harvest


def test_onefile_payload_carries_hash_vendor_inputs() -> None:
    """`ps_hash.c` includes the owned hash family by relative path (issue #2559)."""
    build = (ROOT / "packaging" / "build.sh").read_text(encoding="utf-8")
    for part in (
        "$nroot/src/pyscriptc/vendor/pyscriptc-hashes/include/*.h=pyscriptc/vendor/pyscriptc-hashes/include/",
        "$nroot/src/pyscriptc/vendor/pyscriptc-hashes/src/*.c=pyscriptc/vendor/pyscriptc-hashes/src/",
    ):
        assert part in build


def test_release_checksum_step_lists_each_bundle_file_once(tmp_path: Path) -> None:
    """The v0.13.1 asset duplicated runtime rows because the shell glob already covered them."""
    checksum_line = next(
        line.strip()
        for line in RELEASE_YML.read_text(encoding="utf-8").splitlines()
        if line.strip().startswith("sha256sum pyscriptc-")
    )
    assert "pyscriptc-runtime" not in checksum_line
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for name in (
        "pyscriptc-linux-x86_64",
        "pyscriptc-runtime-cp314-linux-x86_64.tar.zst",
        "pyscriptc-wasm-0.0.0.tar.zst",
    ):
        (bundle / name).write_text(name, encoding="utf-8")
    done = subprocess.run(["bash", "-c", checksum_line], cwd=bundle, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    rows = (bundle / "sha256sums.txt").read_text(encoding="utf-8").splitlines()
    names = [row.split(None, 1)[1] for row in rows]
    assert len(names) == len(set(names)) == 3


def test_release_notes_script_renders_the_top_changelog_entry(tmp_path: Path) -> None:
    """The notes step only runs on a tag, so a script error would surface after PyPI publish."""
    changelog = ROOT / "CHANGELOG.md"
    top = next(line for line in changelog.read_text(encoding="utf-8").splitlines() if line.startswith("## ["))
    version = top[4 : top.index("]")]
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / ".github" / "scripts" / "release_notes.py"),
            f"v{version}",
            str(changelog),
            str(ROOT / ".github" / "release-footer.md"),
            "sigilco/pyscriptc",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith(f"## v{version}")
