## Summary

Closes #2754

An islanded module execs the original source under embedded CPython, and that source can still spell `from pyscriptc import parse` - the compile-time compat veneer the native tree erased. Embedded CPython ships no `pyscriptc` module, so the binary linked successfully and then died at startup with `ModuleNotFoundError`. The issue's reproduction fails exactly that way on master.

The carry ships the facade with the binary. The facade and its pure-Python veneer modules - the transitive closure is `_irnode`, `tacc`, `_runtime_model` and `_runtime_db`, all stdlib-only beyond the closure itself - ride the module record in dependency order as `islandVeneers`, and every seed path (the partial seed, the top-level seed, and the program-wide payload seed, which carries them through `boxed.veneer_sources`) emits one registration call per veneer before its seed. `ps_island_veneer` registers each as a real module object in `sys.modules`, so the facade's PEP 562 lazy import resolves against the carried copies exactly the way the installed package would. A veneer whose exec fails (an optional stdlib piece missing from the host interpreter, the way `_runtime_db` wants sqlite3) drops out of `sys.modules` again: the import then fails at use time exactly the way CPython's own missing module would, never at startup.

Validation:

- the issue's reproduction no longer raises `ModuleNotFoundError`; the veneer executes island-side
- acceptance repro byte-exact against the oracle with `moduleTopLevel: island` confirmed in the report: `parse`/`dump` round trips beside a lambda binding that routes the top level to the island
- new probe `probes/differential/island_veneer_carry.py` byte-exact against pinned CPython in the default non-strict lane (the probe lane's oracle carries `src` on `PYTHONPATH`, so the oracle side resolves the same facade)
- `tests/test_fallback_definitions.py` and `tests/test_island_seed_bytecode.py` pass; ruff check and format clean

Scope note: `pool_map` has no veneer module in the package today (`_LAZY` covers `parse`, `dump`, `Field`, `AfterValidator` and the db helpers), so the carry covers the facade exactly as it ships; when a pool veneer lands it joins the same list.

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
