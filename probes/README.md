# probes/

Committed probe sources for the differential lanes: small programs, one construct each, that a lane compiles with the current compiler, runs next to the pinned CPython and byte-compares on stdout, stderr and exit code.

`probes/differential/` is where a per-PR probe for a newly lowered construct lands (the AGENTS.md differential probe rule).

`probes/divergences/` is where the divergence-ledger probes land, one per ledger row.

`probes/cpython/<suite>/` is where the extraction of CPython's own test
suite lands (#2326): `scripts/cpython_corpus_extract.py` rewrites the
compilable assertion shapes of `test_str`, `test_list`, `test_dict`,
`test_types`, `test_exceptions` and their `string_tests` matrix into
standalone probes, and its `--compile-filter` keeps only the ones that
compile native today. Every probe here is byte-passing by construction —
a difference the lane ever reports in one is a real regression, and a new
extraction whose bytes differ lands as a numbered ledger row instead (the
extraction's first pass found one: divergence 126). The lane compiles
these with `--strict` so an island-routed probe can never read as a
vacuous match. Re-extracting after the compiler grows new lowering is the
intended workflow: every coverage gain automatically unlocks more of the
prewritten corpus.

These sources are inputs only; the runner and the byte comparison are the nightly lane's job, and nothing here is a frozen compat2 gate file.
