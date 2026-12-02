# Offload-boundary report (issue #1458)

Which small set of typed boundaries would recover the most native
execution? `pyscriptc assess` answers that by folding the per-file plane
maps into ranked demotion causes. It is analysis only: it never changes
what compiles, it never hides the island cascade, and divergence 59 keeps
its contract.

Code: `src/pyscriptc/boundary.py` (`boundary.build(file_results,
assessed_imports)`), wired into the assess report as the `boundary` key
and into the text report as the `Offload boundaries:` section. The input
is the same manifest-aware import table the plane map already uses, so a
manifest-bound (`--ffi` or config `ffi`) import never counts as an island
boundary.

## Cause kinds

Each island-planned definition resolves to exactly one root cause:

| Kind | Meaning |
| ---- | ------- |
| `forced-island` | The boundary cannot be typed away: an island-routed import (outside the closed table, e.g. a dynamic framework), a reflection mechanism, or a construct with no typed idiom. |
| `accidental` | A typed boundary or a restructure recovers the definition: untyped config/import glue at module top level, call-chain demotions, mutable-container seams, constructs carrying a typed idiom. |
| `deliberate` | The source marks the definition `@island`; nothing to recover. |

Resolution order per definition: `@island` marker, a fence the definition
itself owns, the module top level island (forced when the refusing
statement names an island-routed import, accidental otherwise), then the
`demotedBy` causes — call chains walk to their terminal cause, `island
class C` is forced, the mutable-container seam is accidental.

## JSON schema, version 1

`report["boundary"]`:

| Key | Type | Meaning |
| --- | ---- | ------- |
| `schemaVersion` | integer | `1`; bump on any shape change |
| `summary.islandDefinitions` | integer | Island-planned definitions folded into causes |
| `summary.forcedIsland` | integer | Definitions whose root is `forced-island` |
| `summary.accidental` | integer | Definitions whose root is `accidental` |
| `summary.deliberate` | integer | Definitions whose root is `deliberate` |
| `topCauses` | array | Causes ranked by `affectedDefinitions`, then `affectedModules`, then `cause` |
| `boundaries` | array | One record per file with island definitions, sorted by `file` |

`topCauses[]`:

| Key | Type | Meaning |
| --- | ---- | ------- |
| `kind` | string | `forced-island`, `accidental` or `deliberate` |
| `cause` | string | Stable cause key: `<file>: import <name>`, `<file>: module top level`, `<file>: <fence or cascade cause>` |
| `root` | object | `file`, optional `line`/`code`/`statement`, `message` or `cause` |
| `definitions` | array of string | Definition names this cause demoted |
| `files` | array of string | Files carrying demoted definitions |
| `recoverable` | integer | Definitions a typed boundary would return to the native plane |
| `suggestion` | string | The actionable step, when one exists |
| `affectedDefinitions` | integer | `len(definitions)` |
| `affectedModules` | integer | `len(files)` |
| `extractionUnit` | string | The file the boundary belongs to (the module to split) |

`boundaries[]`: `file`, `kind` (worst kind in the file), `forcedBy`
(sorted cause labels), `demoted` (sorted names), `recoverable`.

Versioning: additive keys may land without a bump; removing, renaming or
reinterpreting a key bumps `schemaVersion`. Tooling should read the
`kind` strings as an open enum and keep unknown kinds opaque.
