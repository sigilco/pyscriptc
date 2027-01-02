## Summary

Refs #2751

`threading.Thread` args tuples beyond three elements fenced with `PS2002`, but the cap was a rollout guard rather than a machinery limit: every argument rides the callable's closure env with its own static type and is type-checked elementwise against the target's parameters either way, so a wider tuple only asks the env layout for more slots. The structured worker composition the pool veneer desugars to needs seven slots; the ceiling moves to 8 and wider shapes still fence honestly. The same lift applies to `threading.Timer`, which shares the args path (its own cap wording is unchanged here since the composition spells `Thread`).

Validation:

- the seven-argument worker composition the pool veneer desugars to (callable values, shared output slices and error slots across the boundary, looped start and join over a list of threads) compiles strict-native and runs correctly
- new probe `probes/differential/threading_wide_args.py` byte-exact against pinned CPython: seven arguments of mixed types (int, str, float, bool, list, int, int) crossing one boundary
- `tests/test_threading_thread.py` and `tests/test_threading_stress.py` pass
- ruff check and format clean

## Checklist

- [x] Atomic conventional commit(s) authored by you, without co-author trailers
- [x] The last line of this description is `AI Assisted; model <model-name>; harness <harness>` or `AI Assisted: no`
- [x] No emdashes used in markdown documentation or messages
- [x] Markdown formatted with one paragraph per line
- [x] No absolute home paths, personal hostnames or emails in notes
- [x] Docs updated if API/ABI/behavior changed (see `.agents/docs/doc-cadence.md`)
- [x] Tests added or updated for new functionality
- [x] Every newly lowered construct carries a differential probe under `probes/`, or the difference is recorded in `docs/reference/divergence-ledger.json` (AGENTS.md rule)
- [x] Targeted test run passes: `uv run pytest -n 2 <targeted_tests>`
- [x] Lint and format checks pass: `uv run ruff check` and `uv run ruff format --check`

AI Assisted; model devin-2026; harness devin
