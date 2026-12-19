#!/usr/bin/env python3
"""The migration-tail estimator (distribution plan, item B2).

Classifies the self-host census fences into two buckets:

- **migration-driven**: the fence exists because the compiler manipulates
  its IR as dynamic dict shapes (`dict[str, Any]` marshalling, dynval
  boxing, ast-typed annotations, dict-entry key/value typing). The typed
  HIR migration replaces those shapes with typed records, so the fence
  falls when the migration completes - no separate self-hosting work.
- **genuinely dynamic**: the fence exists because the compiler does
  something dynamic in its own right (reflection, host-stdlib usage the
  subset does not cover, dynamic exception construction, isinstance
  dispatch). Migration does not remove these; they need the stdlib
  lowering train, island residence, or a rewrite.

The classification is by fence family plus message pattern, each rule
documented inline. The verdict answers the sequencing question the
distribution plan poses: whether finishing the typed migration is the
self-hosting unblock (the spike thesis) or whether a large dynamic
residue would remain even after it.

Usage: `uv run python scripts/estimate_migration_tail.py` (a few minutes;
the coverage pass re-lowers the compiler).
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pyscriptc.coverage import build_report  # noqa: E402

#: Message substrings that mark a fence migration-driven within a family
#: that is otherwise mixed. Everything about marshalling dict-shaped IR or
#: the dynval sum across unit boundaries is the pre-migration shape.
_MIGRATION_MESSAGES = (
    "island dict arguments carry scalar key and value elements",
    "island cannot marshal dynval",
    "dict entries have one key type and one value type",
    "a dict of any cannot box into the dynamic value sum",
)

#: Families counted wholly migration-driven: the annotation names a host
#: ast type because the pre-migration compiler threads the parse tree
#: deep into lowering; the typed migration converts to typed nodes at the
#: parse edge, so the annotation surface shrinks to the frontend itself.
_MIGRATION_FAMILIES = {
    "unlowered-type-name",
    "module-value",
}

#: Families counted wholly genuinely-dynamic: host-environment usage the
#: compiler keeps whatever the IR shapes become.
_GENUINE_FAMILIES = {
    "reflection",
    "decorators",
    "annotation-other",
    "typing-value",
    "class-body",
}


def classify(family: str, message: str) -> str:
    if family in _GENUINE_FAMILIES or family.startswith("stdlib:"):
        return "genuine"
    if family in _MIGRATION_FAMILIES:
        return "migration"
    if any(marker in message for marker in _MIGRATION_MESSAGES):
        return "migration"
    if family == "type-mismatch":
        # The residue after the marshal rules: operations on values typed
        # `Any` because they came out of a dict-shaped IR node. The shape
        # is the same pre-migration one even when the message does not
        # name the marshal.
        return "migration"
    if family in {
        "field-lookup",
        "name-resolution",
        "local-inference",
        "operator",
        "call-arity",
        "param-inference",
        "return-inference",
        "optional-types",
        "keyword-args",
        "generic-alias",
    }:
        # Inference-limit families: some fall when records become typed
        # (the field lookup on a typed record proves), some are genuine
        # inference limits. Counted mixed - see the report's split.
        return "mixed"
    return "genuine"


def main() -> int:
    report = build_report((ROOT / "src").resolve())
    fences = report["fences"]
    buckets: dict[str, int] = defaultdict(int)
    mixed_families: dict[str, Counter] = defaultdict(Counter)
    for fence in fences:
        family = str(fence.get("family", "?"))
        message = str(fence.get("message", ""))
        verdict = classify(family, message)
        buckets[verdict] += 1
        if verdict == "mixed":
            mixed_families[family][message] += 1
    total = len(fences)
    print(f"self-host fences: {total}")
    for verdict in ("migration", "mixed", "genuine"):
        count = buckets.get(verdict, 0)
        print(f"  {verdict:10s} {count:5d}  {count * 100.0 / total:.1f}%")
    print()
    print("mixed families (the judgment calls), by fence count:")
    for family, messages in sorted(mixed_families.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"  {sum(messages.values()):5d} {family}")
        for message, count in messages.most_common(3):
            print(f"        {count:4d} {message[:80]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
