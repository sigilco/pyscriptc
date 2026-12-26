# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "authorship_guard", Path(__file__).resolve().parents[1] / ".github/scripts/authorship_guard.py"
)
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)

OK = {"owner@example.com"}


def test_owner_commit_passes():
    assert g.check_commit("a" * 40, "owner@example.com", "noreply@github.com", "fix: x\n", OK) == []


def test_bot_author_and_committer_fail():
    errs = g.check_commit(
        "a" * 40, "158243242+devin-ai-integration[bot]@users.noreply.github.com", "cursoragent@cursor.com", "x", OK
    )
    assert len(errs) == 2


def test_coauthor_trailer_fails_in_any_case():
    assert g.check_commit("a" * 40, "owner@example.com", "owner@example.com", "x\n\nco-authored-by: A <a@b>\n", OK)


def test_pr_disclosure_forms():
    m = {"owner"}
    assert g.check_pr("owner", "Body\n\nAI Assisted; model claude-sonnet-5-5; harness Claude Code\n", m) == []
    assert g.check_pr("owner", "Body\n\nAI Assisted: no\n\n", m) == []
    assert g.check_pr("owner", "Body\n", m)
    assert g.check_pr("owner", "AI Assisted; model x\nmore text", m)
    assert g.check_pr("devin-ai-integration[bot]", "AI Assisted: no", m)


def test_workflow_reads_the_current_pr_body():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/authorship.yml").read_text()
    assert "pull-requests: read" in workflow
    assert "github.event.pull_request.body" not in workflow
    assert "gh api" in workflow
