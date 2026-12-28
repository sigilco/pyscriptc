# SPDX-License-Identifier: Apache-2.0
"""Static guards for the pull-request workflow's required-check mirrors."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_shard_mirrors_read_their_own_cell_not_the_matrix_aggregate() -> None:
    """Issue #2552: one failed matrix shard must not fail all three mirrors."""
    assert "RESULT: ${{ needs.unit-shards.result }}" not in CI
    assert "name: unit-shard-result-${{ matrix.group }}" in CI
    assert "path: shard-result/result" in CI
    assert "printf '%s\\n' \"${{ steps.tests.outcome || 'failure' }}\" > shard-result/result" in CI
    assert "needs: [unit-shards, changes]" in CI
    assert "Download this shard's result" in CI
    assert 'echo "shard $GROUP/3: skipped (compiler lanes disabled)"' in CI


def test_root_architecture_document_is_inside_the_documentation_bubble() -> None:
    """Issue #2626: prose-only architecture edits must not queue the matrix."""
    assert "ARCHITECTURE\\.md" in CI
    assert "ARCHITECTURE.md is prose-only" in CI
    assert "workflow changes stay\n          # conservative because .github/ is outside the bubble" in CI
