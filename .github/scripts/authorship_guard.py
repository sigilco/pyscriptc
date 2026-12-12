#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Authorship guard (owner decision 2026-12-11).

Every change that reaches master is authored by the owner. Agents and bots are
never commit author, committer or co-author; involvement is disclosed in the PR
body, ending with the model and harness that did the work (the T3 Code rule).

Checks:
  commits --base SHA --head SHA   author and committer are listed in
                                  .github/authors.txt, no Co-authored-by trailer
  pr --author LOGIN --body-file F the PR author is listed in .github/maintainers.txt
                                  and the last non-empty body line is the disclosure:
                                    AI Assisted; model <model>; harness <harness>
                                    AI Assisted: no
  message FILE                    local commit-msg hook: no Co-authored-by trailer

Exit 1 on any violation, with one line per problem.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB_COMMITTER = "noreply@github.com"
TRAILER = re.compile(r"^\s*co-authored-by\s*:", re.I | re.M)
DISCLOSURE = re.compile(r"^AI Assisted(?:; model (?P<model>[^;\n]+?); harness (?P<harness>[^;\n]+?)|: no)\.?$")


def read_list(path: Path) -> set[str]:
    out = set()
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.add(line.lower())
    return out


def check_commit(sha: str, author_email: str, committer_email: str, body: str, allowed: set[str]) -> list[str]:
    errs = []
    if author_email.lower() not in allowed:
        errs.append(f"{sha[:10]}: author <{author_email}> is not listed in .github/authors.txt")
    if committer_email.lower() not in allowed | {WEB_COMMITTER}:
        errs.append(f"{sha[:10]}: committer <{committer_email}> is not listed in .github/authors.txt")
    if TRAILER.search(body):
        errs.append(f"{sha[:10]}: Co-authored-by trailer (disclose AI help in the PR body instead)")
    return errs


def check_pr(author: str, body: str, maintainers: set[str]) -> list[str]:
    errs = []
    if author.lower() not in maintainers:
        errs.append(f"PR author {author} is not listed in .github/maintainers.txt")
    lines = [ln.strip() for ln in (body or "").splitlines() if ln.strip()]
    last = lines[-1] if lines else ""
    if not DISCLOSURE.match(last):
        errs.append("PR body must end with 'AI Assisted; model <model>; harness <harness>' or 'AI Assisted: no'")
    return errs


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def cmd_commits(base: str, head: str) -> list[str]:
    allowed = read_list(ROOT / ".github/authors.txt")
    errs: list[str] = []
    for sha in git("rev-list", "--no-merges", f"{base}..{head}").split():
        ae, ce = git("log", "-1", "--format=%ae%n%ce", sha).strip().split("\n")[:2]
        body = git("log", "-1", "--format=%B", sha)
        errs += check_commit(sha, ae, ce, body, allowed)
    return errs


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("commits")
    c.add_argument("--base", required=True)
    c.add_argument("--head", default="HEAD")
    r = sub.add_parser("pr")
    r.add_argument("--author", required=True)
    r.add_argument("--body-file", required=True)
    m = sub.add_parser("message")
    m.add_argument("file")
    a = p.parse_args()
    if a.cmd == "commits":
        errs = cmd_commits(a.base, a.head)
    elif a.cmd == "pr":
        errs = check_pr(a.author, Path(a.body_file).read_text(), read_list(ROOT / ".github/maintainers.txt"))
    else:
        errs = ["Co-authored-by trailer"] if TRAILER.search(Path(a.file).read_text()) else []
    for e in errs:
        print(f"::error::{e}" if "GITHUB_ACTIONS" in __import__("os").environ else e)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
