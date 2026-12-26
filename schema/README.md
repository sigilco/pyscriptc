# The pyscriptc envelope schema

One schema, two surfaces: these documents are the source of truth for every
machine-readable output the compiler emits, and both consumers — the CLI's
`--json` output and the SDK's return types — are bound to them. If they can
drift, they will; the binding is what prevents it.

- `diagnostic.schema.json` — the kernel: span, severity, diagnostic, audit
  note. Everything else embeds these definitions. The always-compiles notes
  stream of the tiered ladder emits into them.
- `compile-report.schema.json` — the sidecar every compile writes next to
  its artifact (`<artifact>.report.json`): plane map, island imports, the
  audit notes stream.
- `analysis-reports.schema.json` — the `--json` envelopes of the analysis
  command family (coverage, assess, imports, config, verify).
- `bundle-artifacts.schema.json` — the compiler-to-artifact manifest of the
  locked dependency wheels a bundle carries, including the optional staged
  size accounting of `dependency-manifest.json`.

## The discipline

- The envelope evolves by **addition**. Consumers pin `schemaVersion`, never
  the absence of a key. A breaking change is a version bump and a new
  document, not an edit.
- `scripts/validate_schema.py` validates documents against the schemas —
  dependency-free, exactly the schema vocabulary these files use.
  `tests/test_schema_envelope.py` runs the real commands and validates
  their output; a report shape that moves without its schema fails CI.
- `scripts/gen_sdk_types.py` generates `src/pyscriptc/sdk_types.py` — the
  TypedDicts the SDK returns — from these documents. The same test module
  refuses a stale generation.

Issue #2277; the integration-surface plan is `.agents/docs/integration-surface-plan.md`.
