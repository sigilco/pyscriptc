# SPDX-License-Identifier: Apache-2.0
"""Cheap checks for the pull-request authorship workflow glue."""

from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github" / "workflows" / "authorship.yml").read_text(encoding="utf-8")


def _pr_step_script() -> str:
    lines = WORKFLOW.splitlines()
    index = lines.index("      - name: PR author is a maintainer and the body discloses AI assistance")
    cursor = index + 1
    while lines[cursor].strip() != "run: |":
        cursor += 1
    start = cursor + 1
    script: list[str] = []
    cursor = start
    while cursor < len(lines) and (not lines[cursor].strip() or lines[cursor].startswith("          ")):
        script.append(lines[cursor])
        cursor += 1
    return textwrap.dedent("\n".join(script))


def test_authorship_workflow_reads_the_current_pr_body() -> None:
    assert "pull-requests: read" in WORKFLOW
    assert "BODY: ${{ github.event.pull_request.body }}" not in WORKFLOW
    script = _pr_step_script()
    assert 'gh api "repos/$GITHUB_REPOSITORY/pulls/$PR_NUMBER" --jq .body' in script
    assert "The event payload is frozen" in script


def test_current_pr_body_passes_when_the_original_event_payload_is_stale(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$*" >> "$GH_CALLS"\n'
        "printf 'Visible body\\n\\nAI Assisted; model test-model; harness test-harness\\n'\n",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    calls = tmp_path / "calls"
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "AUTHOR": "espetro",
            "PR_NUMBER": "2712",
            "GH_CALLS": str(calls),
            "GITHUB_REPOSITORY": "sigilco/pyscriptc",
            "RUNNER_TEMP": str(runner_temp),
        }
    )
    done = subprocess.run(
        ["bash", "-c", _pr_step_script()],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr + done.stdout
    assert calls.read_text(encoding="utf-8") == "api repos/sigilco/pyscriptc/pulls/2712 --jq .body\n"
    assert (
        (runner_temp / "pr_body.md")
        .read_text(encoding="utf-8")
        .endswith("AI Assisted; model test-model; harness test-harness\n")
    )
