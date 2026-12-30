# SPDX-License-Identifier: Apache-2.0
"""Static guards for the pull-request workflow's required-check mirrors."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
EMBED = (ROOT / ".github" / "workflows" / "embed.yml").read_text(encoding="utf-8")


def test_shard_mirrors_read_their_own_cell_not_the_matrix_aggregate() -> None:
    """Issue #2552: one failed matrix shard must not fail all three mirrors."""
    assert "RESULT: ${{ needs.unit-shards.result }}" not in CI
    assert "name: unit-shard-result-${{ matrix.group }}" in CI
    assert "path: shard-result/result" in CI
    assert "printf '%s\\n' \"${{ steps.tests.outcome || 'failure' }}\" > shard-result/result" in CI
    assert "needs: [unit-shards, changes]" in CI
    assert "Download this shard's result" in CI
    assert 'echo "shard $GROUP/3: skipped (compiler lanes disabled)"' in CI


def test_windows_wheel_smoke_is_a_ci_lane() -> None:
    """Issue #290: the pure-Python wheel proves install, compile and run on Windows."""
    assert "windows-wheel-smoke:" in CI
    assert "name: windows wheel install smoke" in CI
    assert "runs-on: windows-2022" in CI
    assert "- windows-wheel-smoke" in CI
    assert 'uv pip install --python "$work\\venv\\Scripts\\python.exe" "$($wheel.FullName)" ziglang' in CI
    assert (
        '& "$work\\venv\\Scripts\\pyscriptc.exe" compile "$work\\hello.py" --emit bin -o "$work\\hello-bin.exe"' in CI
    )


def test_root_architecture_doc_is_in_the_documentation_bubble() -> None:
    """Issue #2626: architecture prose must not wake the compiler matrix."""
    match = re.search(r"^\s*bubble='([^']+)'", CI, re.MULTILINE)
    assert match is not None
    bubble = match.group(1)
    assert re.match(bubble, "ARCHITECTURE.md")
    assert re.match(bubble, "docs/guide/python-subset.md")
    assert not re.match(bubble, "README.md")
    assert not re.match(bubble, "src/pyscriptc/compile.py")


def test_apple_mobile_archives_share_the_macos_platform_runner() -> None:
    """Issue #1946's capacity direction, without #2771's cancelling queue."""
    assert "- name: Build the Apple mobile archives and link-check them" in CI
    assert "run: PYSC_SMOKE_SKIP=android packaging/mobile/smoke.sh" in CI
    platform = CI.split("  macos-platform:", 1)[1]
    platform = platform.split("\n  linux-container-suite:", 1)[0]
    assert "runs-on: macos-15-intel" in platform
    assert "runs-on: macos-15\n" not in platform
    assert "group: ci-macos-platform" in platform
    assert "cancel-in-progress: false" in platform
    assert "queue: max" in platform
    warm = platform.index("- name: Warm the runtime-object cache")
    tests = platform.index("uv run pytest -q")
    assert warm < tests
    assert "--fallback=cpython" in platform
    assert "--skip-check" in platform
    assert "--embed-python=host" in platform
    assert 'fractions = "island"' in platform
    mobile = CI.split("  mobile-archives:", 1)[1]
    mobile = mobile.split("\n  # The library receipt", 1)[0]
    assert "os: macos-26" not in mobile
    assert "- os: ubuntu-24.04" in mobile


def test_embed_acceptance_uses_the_available_pr_apple_pool() -> None:
    """The embed PR cell shares the macos-15 capacity direction."""
    assert "- os: macos-15" in EMBED
    assert "os: macos-26" not in EMBED
