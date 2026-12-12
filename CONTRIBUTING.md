# Contributing

Setup, checks and the PR flow are in [docs/project/contributing.md](docs/project/contributing.md). Agent and maintainer notes are in [AGENTS.md](AGENTS.md) and [.agents/docs/](.agents/docs/README.md).

Quick start: `mise trust && mise install`, then `mise run setup` (uv sync + pnpm install). The default task runner is `mise`: `mise run check` (ruff + compat2 unit tests), `mise run test` (full suite), `mise run docs:build` and `mise run docs:validate` (the documentation site). Master is PR-only; use conventional commits and keep each PR to one logical change.

## AI assistance

The PR author is the person who takes responsibility for the change. Commits carry only their identity: no bot author, no `Co-authored-by` trailer. If an agent did any of the work, end the PR body with `AI Assisted; model <model-name>; harness <harness>`; otherwise end it with `AI Assisted: no`. The `authorship guard` check enforces this.

All contributors are covered by, and expected to follow, the [Code of Conduct](CODE_OF_CONDUCT.md).
