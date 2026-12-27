# The compile audit stream (compile-audit/1)

Issue #2231. Every compile writes a machine-readable account of what routed
where and why into the report sidecar (`<artifact>.report.json`), under the
`notes` key. The stream is the agent-facing shape of the same information
the stderr rendering spells for humans: agents read the JSON, people read
the terminal.

The stream emits on every outcome:

- a clean compile carries `notes: []`;
- an island-mode compile (`--fallback=cpython` / `--island`) carries one
  note per routed fence and one plane note per islanded unit no fence
  names, so every unit on the island plane is named exactly once;
- a strict compile that refuses (exit 3) still writes the report, with
  `outcome: "fences"` and the notes naming why - the same account the
  island lane would have routed, because a fence inside a unit means the
  unit cannot compile native either way.

## Note kinds

`fence` — one per lowering fence, deduplicated (a probe replaying a unit
can raise the same refusal twice, and the audit is a report, not a log):

```json
{
  "kind": "fence",
  "code": "PS2002",
  "severity": "note",
  "message": "call to eval is not lowered",
  "unit": "main",
  "plane": "island",
  "span": {"file": "prog.py", "line": 5, "col": 12, "endLine": 5, "endCol": 25},
  "guidance": "rewrite the call into the lowered subset ..."
}
```

`plane` — one per island-planned unit no fence names. A unit whose body
never native-lowered has no fence of its own (the island lane plans it
without probing), so the honest causal chain is the demotion reason the
plane map recorded:

```json
{
  "kind": "plane",
  "severity": "note",
  "unit": "main",
  "plane": "island",
  "reason": "module top level is island",
  "message": "main compiles on the island plane: module top level is island",
  "guidance": "the unit runs on the embedded-CPython island plane; ..."
}
```

## Reading it

`code` is the stable PS-code the stderr rendering prints; it never changes
meaning within a schema version. `guidance` is the rewrite direction where
a mechanical respell exists, or the generic island-plane account
otherwise. `span` follows the IR fence shape (`file`, `line`, `col`,
`endLine`, `endCol`, one-based lines).

## Bundle dependency posture

A bundle compile records `hostDependencyStaging` beside the other report-envelope keys when the legacy host scan matters: `"disabled"` under `--no-host-deps`, or `"host-site-packages"` when at least one dependency root staged from the compiler host. The field is absent when no host-staged dependency affected the artifact. It is not a note because it records a reproducibility posture, not a routed construct.
